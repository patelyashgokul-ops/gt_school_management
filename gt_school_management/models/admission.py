from odoo import models, _
from .core import F, choices, link, require


class Student(models.Model):
    _name = 'gt.school.student'
    _description = 'Student'
    _inherit = 'gt.school.base'
    _mutable = ('active',)
    number = F.Char(required=True)
    name = F.Char(required=True)
    active = F.Boolean(default=True)
    _number = models.Constraint('UNIQUE(company_id,number)', 'Admission number already exists.')

    def _before(self, vals):
        require(not self._school('enrollment').sudo().search_count([('student_id','=',self.id),('state','=','active')]),
                _('Withdraw or finish active enrollments first.'))


class Section(models.Model):
    _inherit = 'gt.school.section'

    def _seats(self, start=None):
        return self.capacity - self._school('enrollment').sudo().search_count([
            ('section_id','=',self.id), ('end','>=',start or self.year_id.start)])

    def _validate(self):
        super()._validate()
        events={}
        for e in self._school('enrollment').sudo().search([('section_id','=',self.id)]):
            first,last=e.start.toordinal(),e.end.toordinal()+1
            events[first]=events.get(first,0)+1
            events[last]=events.get(last,0)-1
        occupied=0
        for d in sorted(events):
            occupied+=events[d]
            require(occupied<=self.capacity, _('Capacity is below existing commitments.'))


class Admission(models.Model):
    _name = 'gt.school.admission'
    _inherit = 'gt.school.base'
    _description = 'Admission application'
    _protected = ('student_id','enrollment_id')
    number = F.Char(required=True)
    name = F.Char(required=True)
    section_id = link('section')
    payer_id = F.Many2one('res.partner', required=True, ondelete='restrict', check_company=True)
    verified = F.Boolean(string='Billing identity verified')
    start = F.Date(required=True)
    student_id = F.Many2one('gt.school.student', readonly=True)
    enrollment_id = F.Many2one('gt.school.enrollment', readonly=True)
    state = choices('draft reviewed admitted rejected', default='draft')

    def _before(self, vals):
        require(self.state == 'draft', _('Application is frozen.'))

    def _validate(self):
        self.section_id.year_id._open(self.start)
        self.payer_id.check_access('read')
        require(self.payer_id.active and self.section_id.grade_id.active, _('Use active records.'))

    def action_review(self):
        self._guard('registrar')
        self._before({})
        self._validate()
        require(self.verified, _('Verify the billing contact first.'))
        return self._transition('reviewed')

    def action_reject(self):
        self._guard('registrar')
        require(self.state == 'reviewed', _('Review first.'))
        return self._transition('rejected')

    def action_admit(self):
        self._guard('registrar')
        if self.state == 'admitted':
            return True
        require(self.state == 'reviewed', _('Review first.'))
        self._verify()
        sec = self.section_id
        with self.env.cr.savepoint():
            student = self._school('student').with_context(active_test=False).search([
                ('number','=',self.number), ('company_id','=',self.company_id.id)])
            if not student:
                student = student.create(dict(name=self.name, number=self.number))
            require(student.active and student.name == self.name, _('Check the existing student identity.'))
            enrollment = self._school('enrollment')._enroll(student, sec, self.start, self.payer_id)
            return self._transition('admitted', student_id=student.id, enrollment_id=enrollment.id)


class Enrollment(models.Model):
    _name = 'gt.school.enrollment'
    _description = 'Annual enrollment'
    _inherit = 'gt.school.base'
    _managed = True
    _mutable = ()
    _rec_name = 'name'
    name = F.Char(required=True)
    year_id = link('year')
    student_id = link('student')
    section_id = link('section')
    previous_id = F.Many2one('gt.school.enrollment', ondelete='restrict')
    payer_id = F.Many2one('res.partner', required=True, ondelete='restrict',
                          groups='gt_school_management.group_registrar,gt_school_management.group_principal,gt_school_management.group_finance')
    grade_label = F.Char(required=True)
    section_label = F.Char(required=True)
    start = F.Date(required=True)
    end = F.Date(required=True)
    state = choices('active withdrawn promoted repeated graduated left')
    _annual = models.Constraint('UNIQUE(student_id,year_id)', 'Already enrolled this year.')
    _successor = models.Constraint('UNIQUE(previous_id)', 'Already promoted.')

    def _enroll(self, student, sec, start, payer, previous=None):
        year = sec.year_id
        year._open(start)
        require(not self._school('attendance.sheet').sudo().search_count([
            ('section_id','=',sec.id),('date','>=',start),('state','=','final')]),
            _('Start after finalized attendance.'))
        require(not self._school('exam.subject').sudo().search_count([
            ('exam_id.section_id','=',sec.id),('exam_id.date','>=',start)]),
            _('Start after the existing examination roster.'))
        require(sec._seats(start)>0 and sec.grade_id.active, _('No available seat in this section.'))
        require(not self.sudo().search_count([('student_id','=',student.id),('year_id','=',year.id)]),
                _('Already enrolled this year.'))
        return self._insert(dict(name=f'{student.number} · {student.name} / {sec.name}', year_id=year.id,
            section_id=sec.id, student_id=student.id, payer_id=payer.id, start=start, end=year.end,
            grade_label=sec.grade_id.name, section_label=sec.code, previous_id=previous and previous.id or False,
            state='active'))

    def _roster(self, sec, day):
        return self.sudo().search([('section_id','=',sec.id),('start','<=',day),('end','>=',day),
                                    ('company_id','=',self.env.company.id)])

    def _cutoff(self, day):
        pass


class Withdrawal(models.Model):
    _name = 'gt.school.withdrawal'
    _description = 'Student withdrawal'
    _inherit = 'gt.school.base'
    _rec_name = 'enrollment_id'
    enrollment_id = link('enrollment')
    date = F.Date(required=True)
    reason = F.Text(required=True)
    state = choices('draft confirmed',default='draft')

    def action_withdraw(self):
        self._guard('registrar')
        e = self.enrollment_id
        e.year_id._open(self.date)
        require(e.state == 'active' and e.start <= self.date <= e.end and self.reason.strip(), _('Invalid withdrawal.'))
        with self.env.cr.savepoint():
            e._cutoff(self.date)
            e._transition('withdrawn',self.reason,end=self.date)
            for g in self._school('guardian.link').sudo().search([('student_id','=',e.student_id.id),
                    ('year_ids','in',[e.year_id.id]), ('state','=','approved')]):
                g._transition('draft', _('Review after withdrawal'))
            return self._transition('confirmed',self.reason)


class Guardian(models.Model):
    _name = 'gt.school.guardian.link'
    _inherit = 'gt.school.base'
    _description = 'Guardian authorization'
    _rec_name = 'partner_id'
    student_id = link('student')
    partner_id = F.Many2one('res.partner', required=True, ondelete='restrict', check_company=True)
    user_id = F.Many2one('res.users', required=True, ondelete='restrict', domain=[('share','=',True)])
    relationship = F.Char(required=True)
    start = F.Date(required=True)
    end = F.Date(required=True)
    year_ids = F.Many2many('gt.school.year', required=True)
    academic = F.Boolean()
    fees = F.Boolean()
    reason = F.Text(required=True)
    state = choices('draft approved revoked expired',default='draft')

    def _before(self, vals):
        if self.state == 'approved' and set(vals)=={'reason'}:
            self._role('principal')
            return
        if self.state != 'draft' or set(vals) != {'reason'}:
            self._role('registrar')
            require(self.state == 'draft', _('Propose a new authorization.'))

    def _validate(self):
        u = self.user_id.sudo()
        require(u.active and u._is_portal() and u.partner_id == self.partner_id and
                self.company_id in u.company_ids and self.start <= self.end and self.year_ids
                and (self.academic or self.fees) and self.reason.strip(), _('Check guardian identity, dates and grants.'))

    def action_approve(self):
        self._guard('principal')
        self._verify()
        require(self.state == 'draft', _('Already decided.'))
        for year in self.year_ids:
            require(self._school('enrollment').search_count([('student_id','=',self.student_id.id),
                    ('year_id','=',year.id)]), _('Select enrolled years only.'))
        return self._transition('approved',self.reason)

    def _end(self, state):
        self._guard('principal')
        require(self.state == 'approved' and self.reason.strip(), _('Approved link and reason required.'))
        return self._transition(state,self.reason)

    def action_revoke(self):
        return self._end('revoked')

    def action_expire(self):
        return self._end('expired')
