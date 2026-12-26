from odoo import api, models, _
from .core import F, choices, link, require, MODULE

STAFF = 'gt_school_management.group_principal'


class Teacher(models.Model):
    _name = 'gt.school.teacher'
    _description = 'Teacher'
    _inherit = 'gt.school.base'
    _rec_name = 'user_id'
    _mutable = ()
    user_id = F.Many2one('res.users', required=True, ondelete='restrict')
    _unique_user = models.Constraint('UNIQUE(company_id,user_id)', 'Teacher already exists.')

    def _validate(self):
        u = self.user_id.sudo()
        require(u.active and u._is_internal() and self.company_id in u.company_ids and
                u.has_group(MODULE+'group_teacher'), _('Choose an internal school teacher.'))


class Assignment(models.Model):
    _name = 'gt.school.assignment'
    _description = 'Teaching assignment'
    _inherit = 'gt.school.base'
    _rec_name = 'name'
    _mutable = ('end',)
    name = F.Char(compute='_label')
    teacher_id = link('teacher')
    section_id = link('section')
    subject_id = link('subject')
    role = choices('class_teacher subject_teacher')
    start = F.Date(required=True)
    end = F.Date(required=True)

    @api.depends('teacher_id','section_id','subject_id')
    def _label(self):
        for r in self:
            r.name = f'{r.teacher_id.display_name} / {r.section_id.name} / {r.subject_id.name}'

    def _before(self, vals):
        if 'end' in vals:
            day=F.Date.to_date(vals['end'])
            model='attendance.sheet' if self.role=='class_teacher' else 'exam.subject'
            domain=[('teacher_id','=',self.teacher_id.id)]
            if self.role=='class_teacher':
                domain.extend([('section_id','=',self.section_id.id),('date','>',day),('date','<=',self.end)])
            else:
                domain.extend([('exam_id.section_id','=',self.section_id.id),('subject_id','=',self.subject_id.id),
                               ('exam_id.date','>',day),('exam_id.date','<=',self.end)])
            require(not self._school(model).sudo().search_count(domain), _('Existing records require this assignment.'))

    def _validate(self):
        self.section_id.year_id._open(self.start,self.end)
        self.teacher_id._validate()
        require(not self._school('slot').sudo().search_count([('assignment_id','=',self.id),('end','>',self.end)]),
                _('Reschedule later periods first.'))

    def _assigned(self, sec, day, subject=None):
        domain = [('company_id','=',self.env.company.id), ('section_id','=',sec.id),
                  ('teacher_id.user_id','=',self.env.uid), ('start','<=',day), ('end','>=',day),
                  ('role','=','subject_teacher' if subject else 'class_teacher')]
        if subject:
            domain.append(('subject_id','=',subject.id))
        a = self.sudo().search(domain,limit=1)
        require(a, _('No matching teaching assignment.'))
        a.teacher_id._validate()
        return a.teacher_id


class Slot(models.Model):
    _name = 'gt.school.slot'
    _description = 'Teaching period'
    _inherit = 'gt.school.base'
    _rec_name = 'assignment_id'
    _mutable = ('weekday','start','end','from_minute','to_minute')
    assignment_id = link('assignment')
    teacher_id = F.Many2one(related='assignment_id.teacher_id',store=True)
    section_id = F.Many2one(related='assignment_id.section_id',store=True)
    weekday = choices('monday tuesday wednesday thursday friday saturday sunday')
    start = F.Date(required=True)
    end = F.Date(required=True)
    from_minute = F.Integer(required=True)
    to_minute = F.Integer(required=True)

    def _validate(self):
        a = self.assignment_id
        a.section_id.year_id._open(self.start,self.end)
        require(a.start <= self.start <= self.end <= a.end and 0 <= self.from_minute < self.to_minute <= 1440,
                _('Check assignment dates and minutes after midnight.'))
        candidates=self.sudo().search([('id','!=',self.id),('weekday','=',self.weekday),
            ('start','<=',self.end),('end','>=',self.start),('from_minute','<',self.to_minute),
            ('to_minute','>',self.from_minute),'|',('teacher_id','=',a.teacher_id.id),
            ('section_id','=',a.section_id.id)])
        weekday='monday tuesday wednesday thursday friday saturday sunday'.split().index(self.weekday)
        for other in candidates:
            first=max(other.start,self.start)
            last=min(other.end,self.end)
            require((last-first).days < (weekday-first.weekday())%7, _('Teacher or class is already booked.'))


class Calendar(models.Model):
    _name = 'gt.school.calendar'
    _description = 'Calendar exception'
    _inherit = 'gt.school.base'
    year_id = link('year')
    date = F.Date(required=True)
    name = F.Char(required=True)
    teaching = F.Boolean()
    _day = models.Constraint('UNIQUE(year_id,date)', 'Duplicate calendar day.')

    def _validate(self):
        self.year_id._open(self.date)
        require(not self._school('attendance.sheet').sudo().search_count([
            ('company_id','=',self.company_id.id),('date','=',self.date)]), _('Attendance already exists.'))


class Sheet(models.Model):
    _name = 'gt.school.attendance.sheet'
    _description = 'Daily attendance'
    _inherit = 'gt.school.base'
    _rec_name = 'section_id'
    _mutable = ('line_ids',)
    section_id = link('section')
    date = F.Date(required=True)
    teacher_id = link('teacher',readonly=True)
    state = choices('draft final',default='draft')
    line_ids = F.One2many('gt.school.attendance.line','sheet_id')
    _daily = models.Constraint('UNIQUE(section_id,date)', 'Attendance already exists.')

    def _before(self, vals):
        for command in vals.get('line_ids', []):
            require(command[0]==1 and command[1] in self.line_ids.ids and set(command[2])=={'status'},
                    _('Edit only the marks on this sheet.'))

    def _eligible(self):
        y = self.section_id.year_id
        y._open(self.date)
        cal = self._school('calendar').search([('year_id','=',y.id),('date','=',self.date)])
        require(self.date <= self._today() and (cal.teaching if cal else str(self.date.isoweekday()) in y.weekdays),
                _('Choose a teaching day up to today.'))
        require(self.teacher_id == self._school('assignment')._assigned(self.section_id,self.date),
                _('Only the assigned teacher may record attendance.'))
        return self._school('enrollment')._roster(self.section_id,self.date)

    @api.model_create_multi
    def create(self, vals_list):
        teacher = self._school('teacher').search([('user_id','=',self.env.uid),('company_id','=',self.env.company.id)],limit=1)
        require(teacher, _('Teacher required.'))
        return super().create([dict(v,teacher_id=teacher.id) for v in vals_list])

    def _validate(self):
        require(self.state == 'draft', _('Final attendance is locked.'))
        roster = self._eligible()
        if not self.line_ids:
            for e in roster:
                self._school('attendance.line')._insert(dict(sheet_id=self.id,enrollment_id=e.id,name=e.name))

    def action_refresh(self):
        self._guard('teacher')
        require(self.state=='draft', _('Final attendance is locked.'))
        for e in self._eligible()-self.sudo().line_ids.enrollment_id:
            self._school('attendance.line')._insert(dict(sheet_id=self.id,enrollment_id=e.id,name=e.name))
        return True

    def action_finalize(self):
        self._guard('teacher')
        roster = self._eligible()
        require(self.state == 'draft' and roster and set(roster.ids)==set(self.sudo().line_ids.enrollment_id.ids)
                and 'unmarked' not in self.line_ids.mapped('status'), _('Check roster and mark every student.'))
        return self._transition('final')


class Line(models.Model):
    _name = 'gt.school.attendance.line'
    _description = 'Attendance entry'
    _inherit = 'gt.school.base'
    _managed = True
    _mutable = ('status',)
    sheet_id = link('attendance.sheet',readonly=True)
    name = F.Char(readonly=True)
    enrollment_id = link('enrollment', groups=STAFF)
    status = choices('unmarked present absent excused', default='unmarked')
    _entry = models.Constraint('UNIQUE(sheet_id,enrollment_id)', 'Duplicate attendance.')

    def _before(self, vals):
        require(self.sheet_id.state == 'draft' and self.sudo().enrollment_id in self.sheet_id._eligible(),
                _('Use a correction for finalized attendance.'))

    def _summary(self, enrollment):
        rows = self.sudo()._read_group([('enrollment_id','=',enrollment.id),('sheet_id.state','=','final')],
                                       ['status'],['__count'])
        counts = dict(rows)
        n = counts.get('present',0)
        d = n + counts.get('absent',0)
        return n,d,('%g%%' % round(n*100/d,2) if d else _('No attendance recorded'))


class Correction(models.Model):
    _name = 'gt.school.correction'
    _description = 'Attendance correction'
    _inherit = 'gt.school.base'
    _rec_name = 'line_id'
    _protected = ('before','stamp')
    line_id = link('attendance.line')
    before = F.Char(readonly=True)
    stamp = F.Datetime(readonly=True)
    after = choices('present absent excused')
    reason = F.Text(required=True)
    state = choices('draft approved denied',default='draft')

    def _validate(self):
        line = self.line_id
        line.sheet_id._eligible()
        require(line.sheet_id.state=='final' and line.status!=self.after and self.reason.strip(), _('Check correction.'))
        self._set(before=line.status,stamp=line.write_date)

    def action_approve(self):
        self._guard('principal')
        line = self.line_id
        line.sheet_id.section_id.year_id._open()
        require(self.state=='draft' and line.status==self.before and self.stamp==line.write_date, _('Stale correction.'))
        line._set(status=self.after)
        return self._transition('approved',self.reason)

    def action_deny(self):
        self._guard('principal')
        self.line_id.sheet_id.section_id.year_id._open()
        require(self.state=='draft', _('Already decided.'))
        return self._transition('denied',self.reason)


class Enrollment(models.Model):
    _inherit = 'gt.school.enrollment'

    def _cutoff(self, day):
        super()._cutoff(day)
        require(not self._school('attendance.line').sudo().search_count([
            ('enrollment_id','=',self.id),('sheet_id.date','>',day)]), _('Later attendance exists.'))
