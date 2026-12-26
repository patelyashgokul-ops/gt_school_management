from odoo.tests import TransactionCase, new_test_user
from odoo.exceptions import AccessError, ValidationError
from odoo import Command


class TestSchool(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.school = cls.env.company
        cls.other = cls.env['res.company'].create({'name':'Other Academy'})
        cls.users = {}
        for role in 'admin principal registrar finance teacher transport employee portal'.split():
            groups = {'portal':'base.group_portal','employee':'base.group_user'}.get(role,'gt_school_management.group_'+role)
            if role=='admin': groups+=',base.group_allow_export'
            cls.users[role] = new_test_user(cls.env, login='fixture_'+role, groups=groups,
                company_id=cls.school.id, company_ids=[Command.set([cls.school.id,cls.other.id])])

    def m(self, name, role='admin'):
        return self.env['gt.school.'+name].with_user(self.users[role])

    def setUp(self):
        super().setUp()
        self.year = self.m('year').create(dict(name='2026-27',code='y7',start='2026-01-01',end='2026-12-31'))
        self.grade = self.m('grade').create(dict(name='Grade 7',code='g7'))
        self.section = self.m('section').create(dict(code='a',year_id=self.year.id,grade_id=self.grade.id,capacity=2))
        self.year.action_open()

    def test_boundaries(self):
        foreign = self.m('grade').with_company(self.other)
        self.assertFalse(foreign.search([]))
        self.assertFalse(foreign._read_group([], ['code']))
        for fn in (lambda:foreign.browse(self.grade.id).read(['name']),
                   lambda:foreign.browse(self.grade.id).export_data(['name']),
                   lambda:foreign.browse(self.grade.id).write({'active':False}),
                   lambda:self.m('grade','employee').search([]),
                   lambda:self.m('event').create({'name':'fake'}),
                   lambda:self.year.with_user(self.users['teacher']).action_close()):
            with self.assertRaises((AccessError,ValidationError,ValueError)):
                fn()

    def test_year(self):
        with self.assertRaises(ValidationError):
            self.m('year').create(dict(name='Overlap',code='y',start='2026-12-01',end='2027-01-31'))
        with self.assertRaises(AccessError):
            self.year.write({'state':'closed'})
        self.year.action_close()
        with self.assertRaises(ValidationError):
            self.section.write({'capacity':1})

    def test_section(self):
        grade = self.m('grade').with_company(self.other).create(dict(name='Grade',code='g7'))
        with self.assertRaises((ValidationError,AccessError)):
            self.m('section').create(dict(code='b',year_id=self.year.id,grade_id=grade.id,capacity=1))


    def admit(self, number='S-007', name='Meera'):
        a = self.m('admission','registrar').create(dict(number=number,name=name,section_id=self.section.id,
            start=self.year.start,payer_id=self.school.partner_id.id,verified=True))
        a.action_review()
        a.action_admit()
        a.action_admit()
        return a.enrollment_id

    def guardian(self,e):
        u=self.users['portal']
        g=self.m('guardian.link','registrar').create(dict(student_id=e.student_id.id,user_id=u.id,
            partner_id=u.partner_id.id,relationship='Parent',start='2025-01-01',end='2030-01-01',
            year_ids=[Command.set([e.year_id.id])],academic=True,fees=True,reason='Verified'))
        g.with_user(self.users['principal']).action_approve()
        return g

    def test_admit(self):
        e=self.admit()
        g=self.guardian(e)
        with self.assertRaises(AccessError):
            self.m('enrollment','portal').search([])
        self.admit('S-008')
        with self.assertRaises(ValidationError):
            self.admit('S-009')
        self.assertEqual(self.m('student','registrar').search_count([]),2)
        self.m('withdrawal','registrar').create(dict(enrollment_id=e.id,date=e.start,reason='Moved')).action_withdraw()
        self.assertEqual(g.state,'draft')
        self.assertEqual(e.end,e.start)
