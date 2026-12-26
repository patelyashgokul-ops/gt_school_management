import math
from odoo import models, _
from .core import F, choices, link, require
from .academic import STAFF


class Exam(models.Model):
    _name = 'gt.school.exam'
    _description = 'School exam'
    _inherit = 'gt.school.base'
    _mutable = ('reason',)
    name = F.Char(required=True)
    section_id = link('section')
    date = F.Date(required=True)
    state = choices('draft submitted published',default='draft')
    revision = F.Integer(readonly=True)
    _protected = ('revision',)
    reason = F.Text(string='Revision reason')
    subject_ids = F.One2many('gt.school.exam.subject','exam_id',readonly=True)

    def _validate(self):
        self.section_id.year_id._open(self.date)

    def _coverage(self):
        self._validate()
        roster = self._school('enrollment')._roster(self.section_id,self.date)
        require(roster and self.subject_ids, _('Add subjects and enrollments.'))
        for subject in self.subject_ids:
            marks = subject.mark_ids
            require(set(marks.enrollment_id.ids)==set(roster.ids) and 'pending' not in marks.mapped('status'),
                    _('Complete every subject roster before submission.'))
            for mark in marks:
                mark._score()
        return roster

    def action_submit(self):
        self._guard('principal')
        require(self.state=='draft', _('Only draft exams can be submitted.'))
        self._coverage()
        return self._transition('submitted')

    def action_publish(self):
        self._guard('principal')
        require(self.state=='submitted', _('Only submitted exams can be published.'))
        roster = self._coverage()
        rev = self.revision+1
        with self.env.cr.savepoint():
            for e in roster:
                items=[]
                for sub in self.subject_ids:
                    mark=sub.mark_ids.filtered(lambda r:r.enrollment_id==e)
                    items.append(dict(subject=sub.subject_id.name,maximum=sub.maximum,status=mark.status,
                                      score=mark.score if mark.status=='scored' else None))
                numeric=all(i['status']=='scored' for i in items)
                pct=('%g%%' % round(100*sum(i['score'] for i in items)/sum(i['maximum'] for i in items),2)
                     if numeric else False)
                summary=' · '.join(i['subject']+' '+('%g/%g' % (i['score'],i['maximum'])
                                   if i['status']=='scored' else self.env._('Absent')) for i in items)
                self._school('result.version')._insert(dict(enrollment_id=e.id,exam_id=self.id,revision=rev,
                    publisher_id=self.env.uid,percentage=pct,summary=summary,
                    snapshot=dict(year=e.year_id.name,grade=e.grade_label,section=e.section_label,
                                  exam=self.name,date=str(self.date),items=items)))
            return self._transition('published',self.reason,revision=rev,reason=False)

    def action_revise(self):
        self._guard('principal')
        self._validate()
        require(self.state=='published' and (self.reason or '').strip(), _('Give a reason to revise published marks.'))
        return self._transition('draft', self.reason)


class Subject(models.Model):
    _name = 'gt.school.exam.subject'
    _description = 'Exam paper'
    _inherit = 'gt.school.base'
    _rec_name = 'name'
    exam_id = link('exam')
    subject_id = link('subject')
    teacher_id = link('teacher')
    maximum = F.Float(required=True, default=100)
    name = F.Char(compute='_label')
    mark_ids = F.One2many('gt.school.mark','subject_id')
    _paper = models.Constraint('UNIQUE(exam_id,subject_id)', 'Duplicate subject.')

    def _label(self):
        for s in self:
            s.name = f'{s.exam_id.name} / {s.subject_id.name}'

    def _validate(self):
        exam = self.exam_id
        exam._validate()
        require(exam.state=='draft' and not exam.revision and math.isfinite(self.maximum) and self.maximum>0,
                _('Check exam stage and maximum.'))
        self._school('assignment').with_user(self.teacher_id.user_id)._assigned(exam.section_id,exam.date,self.subject_id)
        for e in self._school('enrollment')._roster(exam.section_id,exam.date):
            self._school('mark')._insert(dict(subject_id=self.id,enrollment_id=e.id,name=e.name))


class Mark(models.Model):
    _name = 'gt.school.mark'
    _description = 'Student mark'
    _inherit = 'gt.school.base'
    _managed = True
    _mutable = ('status','score')
    subject_id = link('exam.subject',readonly=True)
    enrollment_id = link('enrollment',groups=STAFF)
    name = F.Char(readonly=True)
    status = choices('pending absent scored',default='pending')
    score = F.Float()
    _mark = models.Constraint('UNIQUE(subject_id,enrollment_id)', 'Duplicate mark.')

    def _score(self):
        require(math.isfinite(self.score) and 0<=self.score<=self.subject_id.maximum
                and (self.status=='scored' or not self.score), _('Check status and score.'))

    def _validate(self):
        s = self.subject_id
        exam = s.exam_id
        exam._validate()
        require(self.sudo().enrollment_id in self._school('enrollment')._roster(exam.section_id,exam.date),
                _('Enrollment no longer eligible.'))
        require(exam.state=='draft' and s.teacher_id==self._school('assignment')._assigned(
                exam.section_id,exam.date,s.subject_id), _('Paper locked or teacher changed.'))
        self._score()


class Version(models.Model):
    _name = 'gt.school.result.version'
    _description = 'Published report card'
    _inherit = 'gt.school.base'
    _rec_name = 'enrollment_id'
    _order = 'revision desc,id desc'
    _managed = True
    _mutable = ()
    enrollment_id = link('enrollment')
    exam_id = link('exam')
    revision = F.Integer(required=True)
    publisher_id = F.Many2one('res.users',required=True,ondelete='restrict')
    snapshot = F.Json(required=True)
    percentage = F.Char()
    summary = F.Text(required=True)
    _version = models.Constraint('UNIQUE(exam_id,enrollment_id,revision)', 'Already published.')

    def _latest(self,e):
        seen = {}
        for row in self.sudo().search([('enrollment_id','=',e.id)]):
            seen.setdefault(row.exam_id.id,row)
        return list(seen.values())


class Enrollment(models.Model):
    _inherit = 'gt.school.enrollment'

    def _cutoff(self, day):
        super()._cutoff(day)
        require(not self._school('mark').sudo().search_count([('enrollment_id','=',self.id),
            ('subject_id.exam_id.date','>',day)]), _('Later exam roster exists.'))
