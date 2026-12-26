from odoo import api, models, _
from .core import F, choices, link, require, MODULE
from .fees import finance


class Section(models.Model):
    _inherit = 'gt.school.section'
    assignment_ids = F.One2many('gt.school.assignment','section_id',readonly=True)
    enrolled = F.Integer(compute='_metrics')
    incomplete = F.Integer(compute='_metrics')
    unpublished = F.Integer(compute='_metrics')
    pending = F.Integer(compute='_metrics',string='Pending decisions')
    late = F.Integer(compute='_metrics',string='Overdue installments')

    def _domains(self):
        return {
            'enrolled':('enrollment',[]),
            'incomplete':('attendance.sheet',[('state','=','draft')]),
            'unpublished':('exam',[('state','!=','published')]),
            'pending':('promotion',[('state','!=','confirmed')]),
        }

    def _late_lines(self):
        finance(self)
        charges=self._school('charge').search([('enrollment_id.section_id','in',self.ids)])
        return {c:c._due_lines(self._today()) for c in charges}

    @api.depends_context('uid','company')
    def _metrics(self):
        for key,(model,domain) in self._domains().items():
            target=self._school(model)
            counts=dict(target._read_group(domain+[('section_id','in',self.ids)],['section_id'],['__count'])
                        if target.has_access('read') else [])
            for s in self:
                s[key]=counts.get(s,0)
        for s in self:
            s.late=0
        if self.env.user.has_group(MODULE+'group_finance') and self.env.user.has_group('account.group_account_invoice'):
            for c,lines in self._late_lines().items():
                s=c.enrollment_id.section_id
                s.late+=len(lines)

    def _drill(self,key):
        self.ensure_one()
        self.check_access('read')
        model,domain=self._domains()[key]
        target=self._school(model)
        target.check_access('read')
        return dict(type='ir.actions.act_window',name=target._description,res_model=target._name,
                    view_mode='list,form',domain=domain+[('section_id','=',self.id)])

    def action_enrolled(self):
        return self._drill('enrolled')

    def action_incomplete(self):
        return self._drill('incomplete')

    def action_unpublished(self):
        return self._drill('unpublished')

    def action_pending(self):
        return self._drill('pending')

    def action_late(self):
        self.ensure_one()
        self.check_access('read')
        return dict(type='ir.actions.act_window',name=_('Overdue installments'),res_model='account.move.line',
            view_mode='list,form',domain=[('id','in',[l.id for rows in self._late_lines().values() for l in rows])])

    def print_values(self):
        self.ensure_one()
        self.check_access('read')
        self._role('principal','registrar')
        rows=self._school('enrollment').search([('section_id','=',self.id)])
        return self.name,[_('Admission'),_('Student'),_('From'),_('Through')],[
            (e.student_id.number,e.student_id.name,e.start,e.end) for e in rows]


class Sheet(models.Model):
    _inherit = 'gt.school.attendance.sheet'

    def print_values(self):
        self.ensure_one()
        self.check_access('read')
        require(self.state=='final', _('Finalize before printing.'))
        return f'{self.section_id.name} · {self.date}',[_('Student'),_('Attendance')],[
            (l.name,l.status) for l in self.line_ids]


class PassengerList(models.Model):
    _name = 'gt.school.passengers'
    _inherit = 'gt.school.base'
    _description = 'Daily bus roster'
    _rec_name = 'route_id'
    route_id = link('route')
    date = F.Date(required=True)
    direction = choices('outbound return')

    def print_values(self):
        self.ensure_one()
        self.check_access('read')
        rows=self._school('rider').search([('route_id','=',self.route_id.id),('direction','=',self.direction),
                                          ('start','<=',self.date),('end','>=',self.date)])
        return f'{self.route_id.name} · {self.date} · {self.direction}',[_('Stop'),_('Passenger')],[
            (r.stop_id.name,r.name) for r in rows.sorted(lambda r:r.stop_id.sequence)]


class Rider(models.Model):
    _inherit = 'gt.school.rider'

    def print_values(self):
        self.ensure_one()
        self.check_access('read')
        return self.route_id.name,[_('Passenger'),_('Stop'),_('From'),_('Through')],[
            (self.name,self.stop_id.name,self.start,self.end)]


class Results(models.Model):
    _inherit = 'gt.school.result.version'

    def print_values(self):
        self.ensure_one()
        self.check_access('read')
        return f"{self.enrollment_id.name} · {self.snapshot['exam']} · v{self.revision} · {self.percentage or ''}",[
            _('Subject'),_('Score'),_('Maximum')],[(i['subject'],i['score'] if i['status']=='scored' else _('Absent'),
            i['maximum']) for i in self.snapshot['items']]


class Charge(models.Model):
    _inherit = 'gt.school.charge'
    checked = F.Datetime(readonly=True,index=True)

    def print_values(self):
        self.ensure_one()
        self.check_access('read')
        finance(self)
        rows=self.search([('enrollment_id','=',self.enrollment_id.id),('move_id.state','=','posted')])
        return self.enrollment_id.name,[_('Period'),_('Category'),_('Billed'),_('Payments'),_('Open'),_('Overdue')],[
            [c.period,c.category]+[c.currency_id.format(c[k]) for k in ('billed','cash','outstanding','overdue')]
            for c in rows]

    def _sync_tasks(self):
        owner=self.plan_id.owner_id.sudo()
        require(owner.active and self.company_id in owner.company_ids and owner.has_group(MODULE+'group_finance')
                and owner.has_group('account.group_account_invoice'), _('Configure a valid school finance owner.'))
        due=self._due_lines(self._today())
        reminders=self._school('reminder')
        current=reminders.search([('charge_id','=',self.id)])
        for item in current:
            if item.line_id not in due and item.activity_id:
                item.activity_id.unlink()
        for line in due:
            item=current.filtered(lambda r:r.line_id==line)
            if not item:
                item=reminders._insert(dict(charge_id=self.id,line_id=line.id))
            if not item.activity_id:
                activity=self.move_id.with_context(mail_activity_quick_update=True).activity_schedule(
                    'mail.mail_activity_data_todo',user_id=owner.id,date_deadline=self._today(),
                    summary=_('Review overdue installment'))
                item._set(activity_id=activity.id)
            elif item.activity_id.user_id!=owner:
                item.activity_id.with_context(mail_activity_quick_update=True).user_id=owner
        self._set(checked=F.Datetime.now())

    @api.model
    def _cron_overdue(self):
        for school in self.env['res.company'].search([]):
            model=self.with_company(school)
            rows=model.search([('company_id','=',school.id)],order='checked asc nulls first,id',limit=100)
            if rows:
                model._serialize()
                for c in rows:
                    c._sync_tasks()


class Reminder(models.Model):
    _name = 'gt.school.reminder'
    _description = 'Installment activity binding'
    _inherit = 'gt.school.base'
    _rec_name = 'charge_id'
    _managed = True
    _mutable = ()
    charge_id = link('charge')
    line_id = F.Many2one('account.move.line',required=True,ondelete='cascade')
    activity_id = F.Many2one('mail.activity',ondelete='set null')
    _single = models.Constraint('UNIQUE(line_id)', 'Duplicate installment task.')
