from collections import Counter
from odoo import models, _
from .core import F, choices, link, require


class Route(models.Model):
    _name = 'gt.school.route'
    _description = 'School bus route'
    _inherit = 'gt.school.base'
    _mutable = ('capacity','user_id')
    name = F.Char(required=True)
    capacity = F.Integer(required=True)
    user_id = F.Many2one('res.users',required=True,ondelete='restrict')

    def _validate(self):
        u = self.user_id.sudo()
        require(self.capacity>0 and self.company_id in u.company_ids and u.has_group('gt_school_management.group_transport'),
                _('Check transport owner and capacity.'))
        for direction in ('outbound','return'):
            events=Counter()
            for row in self._school('rider').sudo().search([('route_id','=',self.id),('direction','=',direction)]):
                events[row.start.toordinal()]+=1
                events[row.end.toordinal()+1]-=1
            load=0
            for day in sorted(events):
                load+=events[day]
                require(load<=self.capacity, _('Route capacity exceeded.'))


class Stop(models.Model):
    _name = 'gt.school.stop'
    _description = 'Bus stop'
    _inherit = 'gt.school.base'
    _order = 'route_id,sequence'
    route_id = link('route')
    sequence = F.Integer(required=True)
    name = F.Char(required=True)
    _position = models.Constraint('UNIQUE(route_id,sequence)', 'Duplicate stop sequence.')


class Rider(models.Model):
    _name = 'gt.school.rider'
    _description = 'Passenger allocation'
    _inherit = 'gt.school.base'
    _mutable = ('end',)
    name = F.Char(related='enrollment_id.student_id.name',store=True,groups=False)
    enrollment_id = link('enrollment',groups='gt_school_management.group_registrar,gt_school_management.group_principal')
    route_id = link('route')
    stop_id = link('stop')
    direction = choices('outbound return')
    start = F.Date(required=True)
    end = F.Date(required=True)

    def _before(self, vals):
        require(F.Date.to_date(vals['end']) <= self.end, _('End this allocation before transferring.'))

    def _validate(self):
        e=self.enrollment_id
        e.year_id._open(self.start,self.end)
        require(e.start<=self.start<=self.end<=e.end and self.stop_id.route_id==self.route_id,
                _('Check stop and enrollment dates.'))
        require(not self.sudo().search_count([('id','!=',self.id),('enrollment_id','=',e.id),
            ('direction','=',self.direction),('start','<=',self.end),('end','>=',self.start)]),
            _('Already assigned for this direction.'))
        self.route_id._validate()


class Enrollment(models.Model):
    _inherit = 'gt.school.enrollment'

    def _cutoff(self, day):
        super()._cutoff(day)
        for r in self._school('rider').sudo().search([('enrollment_id','=',self.id),('end','>',day)]):
            require(r.start<=day, _('Review future bus allocations first.'))
            r._set(end=day)


class Promotion(models.Model):
    _name = 'gt.school.promotion'
    _description = 'Promotion batch'
    _inherit = 'gt.school.base'
    _rec_name = 'section_id'
    _protected = ('seats','balance','missing','snapshot')
    section_id = link('section')
    enrollment_ids = F.Many2many('gt.school.enrollment',string='Students (empty for entire active class)')
    decision = choices('promoted repeated left graduated')
    target_id = F.Many2one('gt.school.section',ondelete='restrict',string='Destination')
    seats = F.Integer(readonly=True)
    balance = F.Float(readonly=True,string='Open balance for review')
    missing = F.Integer(readonly=True,string='Missing results')
    snapshot = F.Json(readonly=True)
    reason = F.Text()
    state = choices('draft previewed confirmed',default='draft')

    def _before(self, vals):
        require(self.state=='draft' or (self.state=='previewed' and set(vals)=={'reason'}), _('Batch is frozen.'))

    def _review(self):
        src=self.section_id
        src.year_id._open()
        target=self.target_id
        rows=self.enrollment_ids or self._school('enrollment').search([
            ('section_id','=',src.id),('state','=','active')])
        require(rows and all(e.state=='active' and e.section_id==src for e in rows), _('Select active students in this class.'))
        if self.decision in ('promoted','repeated'):
            nxt=self._school('year').search([('start','>',src.year_id.end)],order='start',limit=1)
            require(target and target.year_id==nxt, _('Select the immediately following academic year.'))
            nxt._open()
            require((target.grade_id==src.grade_id if self.decision=='repeated' else
                     target.grade_id.sequence>src.grade_id.sequence), _('Check the destination grade order.'))
            require(target._seats()>=len(rows), _('Insufficient seats for the full selection.'))
            require(not self._school('enrollment').search_count([('student_id','in',rows.student_id.ids),
                    ('year_id','=',nxt.id)]), _('A student already has a destination enrollment.'))
        else:
            require(not target, _('Exit decisions cannot have a destination.'))
        results=self._school('result.version').search([('enrollment_id','in',rows.ids)])
        charges=self._school('charge').sudo().search([('enrollment_id','in',rows.ids)])
        return rows,dict(seats=target._seats() if target else 0,
                         balance=sum(c._summary()['outstanding'] for c in charges),
                         missing=len(rows-results.enrollment_id),
                         snapshot=[sorted(rows.ids),sorted(results.ids),[[c.id,c.move_id.amount_residual,c.move_id.state] for c in charges]])

    def action_preview(self):
        self._guard('principal')
        require(self.state=='draft', _('Create a new preview.'))
        return self._transition('previewed',**self._review()[1])

    def action_confirm_promotion(self):
        self._guard('principal')
        require(self.state=='previewed', _('Preview the batch first.'))
        rows,vals=self._review()
        require(all(self[k]==v for k,v in vals.items()), _('Preview changed. Review a new batch.'))
        require(not self.missing or (self.reason or '').strip(), _('Explain the missing result exception.'))
        with self.env.cr.savepoint():
            for e in rows.sorted('id'):
                if self.target_id:
                    successor=e._enroll(e.student_id,self.target_id,self.target_id.year_id.start,e.payer_id,e)
                    e._event(_('Successor enrollment %s',successor.id),self.reason)
                e._transition(self.decision,self.reason)
            return self._transition('confirmed',self.reason)
