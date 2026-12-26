from odoo.tests import TransactionCase, new_test_user, HttpCase
from odoo.exceptions import AccessError, ValidationError
from odoo import Command


class SchoolFixture:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.school = cls.env.company
        cls.school.currency_id = cls.env.ref('base.INR')
        cls.other = cls.env['res.company'].create({'name':'Other Academy'})
        cls.users = {}
        for role in 'admin principal registrar finance teacher transport employee portal'.split():
            groups = {'portal':'base.group_portal','employee':'base.group_user'}.get(role,'gt_school_management.group_'+role)
            if role=='admin': groups+=',base.group_allow_export'
            cls.users[role] = new_test_user(cls.env, login='fixture_'+role, context={'no_reset_password':True}, groups=groups,
                company_id=cls.school.id, company_ids=[Command.set([cls.school.id,cls.other.id])])

    def m(self, name, role='admin'):
        return self.env['gt.school.'+name].with_user(self.users[role])

    def setUp(self):
        super().setUp()
        self.year = self.m('year').create(dict(name='2026-27',code='y7',start='2026-01-01',end='2026-12-31'))
        self.grade = self.m('grade').create(dict(name='Grade 7',code='g7'))
        self.section = self.m('section').create(dict(code='a',year_id=self.year.id,grade_id=self.grade.id,capacity=2))
        self.year.action_open()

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

    def assign(self):
        self.teacher = self.m('teacher').create(dict(user_id=self.users['teacher'].id))
        self.math = self.m('subject').create(dict(code='M',name='Maths'))
        for role in ['class_teacher','subject_teacher']:
            self.assignment=self.m('assignment').create(dict(teacher_id=self.teacher.id,section_id=self.section.id,
                role=role,subject_id=self.math.id,start=self.year.start,end=self.year.end))

    def bill(self,e,total=30000,term=None):
        f=self.users['finance']
        f.write({'group_ids':[Command.link(self.env.ref('account.group_account_manager').id)]})
        if not self.school.chart_template:
            self.env['account.chart.template'].try_loading('generic_coa',self.school,install_demo=False)
        product=self.env['product.product'].create(dict(name='Tuition',type='service',taxes_id=[Command.clear()]))
        plan=self.m('plan','finance').create(dict(name='Tuition',category='Tuition',period='Annual',
            date=e.start,year_id=e.year_id.id,grade_id=e.section_id.grade_id.id,product_id=product.id,
            term_id=(term or self.env.ref('account.account_payment_term_immediate')).id,amount=total))
        batch=self.m('billing','finance').create(dict(plan_id=plan.id,enrollment_ids=[Command.set(e.ids)]))
        batch.action_generate()
        with self.assertRaises(ValidationError): batch.action_generate()
        c=self.m('charge','finance').search([('enrollment_id','=',e.id)])
        c.move_id.action_post()
        return c

    def pay(self,c,amount):
        m=c.move_id
        bank=m.env['account.journal'].search([('company_id','=',m.company_id.id),('type','=','bank')],limit=1)
        bank.inbound_payment_method_line_ids[:1].payment_account_id=bank.default_account_id
        w=m.env['account.payment.register'].with_context(active_model='account.move',active_ids=m.ids).create(
            dict(amount=amount,journal_id=bank.id))
        return w._create_payments()

    def publish(self,e):
        self.assign()
        exam=self.m('exam','principal').create(dict(name='Final',section_id=e.section_id.id,date=e.start))
        sub=self.m('exam.subject','principal').create(dict(exam_id=exam.id,subject_id=self.math.id,
                                                       teacher_id=self.teacher.id,maximum=100))
        with self.assertRaises(ValidationError): exam.action_submit()
        mark=sub.mark_ids.with_user(self.users['teacher'])
        mark.write(dict(score=82,status='scored'))
        exam.action_submit()
        exam.action_publish()
        return exam,mark

    def promote(self,e):
        year=self.m('year').create(dict(name='2027-28',code='y8',start='2027-01-01',end='2027-12-31'))
        grade=self.m('grade').create(dict(name='Grade 8',code='G8',sequence=20))
        sec=self.m('section').create(dict(year_id=year.id,grade_id=grade.id,code='A',capacity=2))
        year.action_open()
        p=self.m('promotion','principal').create(dict(section_id=e.section_id.id,target_id=sec.id,decision='promoted'))
        p.action_preview()
        p.action_confirm_promotion()
        with self.assertRaises(ValidationError): p.action_confirm_promotion()
        return self.m('enrollment','registrar').search([('previous_id','=',e.id)])

class TestSchool(SchoolFixture, TransactionCase):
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

    def test_attendance(self):
        self.assign()
        e=self.admit()
        line=self.m('attendance.line','teacher')
        self.assertEqual(line._summary(e)[1],0)
        for day in range(1,29):
            import datetime
            date=datetime.date(2026,1,day)
            if date.weekday()>4: continue
            s=self.m('attendance.sheet','teacher').create(dict(section_id=self.section.id,date=date))
            if day==1:
                with self.assertRaises(ValidationError): s.action_finalize()
            s.line_ids.write({'status':'absent' if day<=2 else 'present'})
            s.action_finalize()
        self.assertEqual(line._summary(e),(18,20,'90%'))
        with self.assertRaises(ValidationError): s.line_ids.write({'status':'absent'})
        c=self.m('correction','teacher').create(dict(line_id=s.line_ids.id,after='excused',reason='Leave'))
        c.with_user(self.users['principal']).action_approve()
        self.assertEqual(line._summary(e)[:2],(17,19))

    def test_slot(self):
        self.assign()
        v=dict(assignment_id=self.assignment.id,weekday='monday',start=self.year.start,end=self.year.end,
               from_minute=480,to_minute=540)
        self.m('slot').create(v)
        with self.assertRaises(ValidationError): self.m('slot').create(v)
        self.m('slot').create(dict(v,from_minute=540,to_minute=600))


    def test_bill(self):
        c=self.bill(self.admit())
        self.assertEqual(c._summary()['outstanding'],30000)
        with self.assertRaises(AccessError): c.move_id.copy()
        self.pay(c,20000)
        self.assertEqual(c._summary()['outstanding'],10000)
        self.assertEqual(c._summary()['cash'],20000)
        self.year.action_close()
        self.pay(c,10000)
        self.assertEqual(c._summary()['outstanding'],0)

    def test_results(self):
        e=self.admit()
        exam,mark=self.publish(e)
        versions=self.m('result.version','principal')
        self.assertEqual(versions._latest(e)[0].percentage,'82%')
        with self.assertRaises(ValidationError): mark.write({'score':0})
        exam.write({'reason':'Recheck'})
        exam.action_revise()
        mark.write({'score':0})
        self.assertEqual(versions._latest(e)[0].percentage,'82%')
        exam.action_submit()
        exam.action_publish()
        self.assertEqual(versions._latest(e)[0].percentage,'0%')
        self.assertEqual(versions.search_count([]),2)


    def test_rollover(self):
        e=self.admit()
        self.publish(e)
        c=self.bill(e)
        self.pay(c,20000)
        new=self.promote(e)
        self.assertEqual(new.student_id,e.student_id)
        self.assertEqual(c.enrollment_id,e)
        self.assertEqual(self.m('charge','finance').search_count([]),1)
        next_bill=self.bill(new,32000)
        self.assertEqual(sum(x._summary()['outstanding'] for x in (c,next_bill)),42000)
        self.year.action_close()
        self.pay(c,10000)
        self.assertEqual(sum(x._summary()['outstanding'] for x in (c,next_bill)),32000)
        self.assertEqual(self.m('result.version','principal')._latest(e)[0].percentage,'82%')

    def test_bus(self):
        route=self.m('route').create(dict(name='Blue',capacity=1,user_id=self.users['transport'].id))
        stop=self.m('stop').create(dict(name='Park',sequence=1,route_id=route.id))
        e=self.admit()
        other=self.admit('S-008')
        v=dict(route_id=route.id,stop_id=stop.id,enrollment_id=e.id,direction='return',start=e.start,end=e.end)
        rider=self.m('rider','registrar').create(v)
        with self.assertRaises(ValidationError):
            self.m('rider','registrar').create(dict(v,enrollment_id=other.id))
        self.assertEqual(rider.with_user(self.users['transport']).name,'Meera')




    def test_credit(self):
        c=self.bill(self.admit())
        move=c.move_id
        credit=move._reverse_moves()
        credit.action_post()
        self.assertEqual(c._summary()['outstanding'],0)
        credit.line_ids.filtered(lambda l:l.account_type=='asset_receivable').remove_move_reconcile()
        self.assertEqual(c._summary()['credit'],30000)
        self.assertEqual(c._summary()['outstanding'],30000)
        (move+credit).line_ids.filtered(lambda l:l.account_type=='asset_receivable').reconcile()
        self.assertEqual(c._summary()['outstanding'],0)
        self.assertEqual(c._summary()['adjustments'],30000)
        self.assertEqual(c._summary()['cash'],0)

    def test_unmatch(self):
        c=self.bill(self.admit())
        payment=self.pay(c,20000)
        lines=c.move_id.line_ids.filtered(lambda l:l.account_type=='asset_receivable')
        lines.remove_move_reconcile()
        self.assertEqual(c._summary()['cash'],0)
        self.assertEqual(c._summary()['outstanding'],30000)
        (lines+payment.move_id.line_ids.filtered(lambda l:l.account_type=='asset_receivable')).reconcile()
        self.assertEqual(c._summary()['outstanding'],10000)

    def test_terms(self):
        from unittest.mock import patch
        import datetime
        e=self.admit()
        term=self.env['account.payment.term'].create(dict(name='Two halves',line_ids=[
            Command.create(dict(value='percent',value_amount=50,nb_days=1)),
            Command.create(dict(value='percent',value_amount=50,nb_days=31))]))
        c=self.bill(e,20000,term)
        with patch.object(type(c),'_today',return_value=datetime.date(2026,2,1)):
            self.assertEqual(c._summary()['overdue'],10000)
            self.assertEqual(c._summary()['outstanding'],20000)

    def test_denials(self):
        e=self.admit()
        self.assign()
        from odoo.exceptions import UserError
        for role in ('portal','teacher','transport','employee'):
            with self.assertRaises(AccessError):
                self.m('enrollment',role).browse(e.id).read(['name'])
        with self.assertRaises(AccessError):
            self.m('admission','teacher').create({})
        with self.assertRaises(AccessError):
            self.m('event','principal').search([],limit=1).write({'name':'altered'})
        with self.assertRaises(AccessError):
            e.unlink()
        with self.assertRaises(ValidationError):
            self.m('attendance.sheet','teacher').create(dict(section_id=e.section_id.id,date='2026-01-04'))
        with self.assertRaises(UserError):
            self.m('admission','registrar').with_context(default_state='admitted').create(dict(name='X',number='X'))

    def test_masked_family(self):
        e=self.admit()
        g=self.guardian(e)
        principal=self.users['principal']
        api=self.m('guardian.link','portal')
        self.assertTrue(api._family_page(e.id)['row']['academic'])
        g.with_user(principal).action_expire()
        self.assertFalse(api._family_page(e.id))
        self.assertFalse(self.m('guardian.link','employee')._family_page(e.id))

    def test_replacement(self):
        c=self.bill(self.admit())
        old=c.move_id
        old.button_draft()
        old.button_cancel()
        c.write({'reason':'Correct cancelled invoice'})
        c.action_replace()
        self.assertNotEqual(c.move_id,old)
        with self.assertRaises(ValidationError): old.button_draft()
        self.assertEqual(self.m('document','finance').search_count([('charge_id','=',c.id)]),2)


class TestSchoolPortal(SchoolFixture, HttpCase):
    def test_family(self):
        e=self.admit()
        g=self.guardian(e)
        self.publish(e)
        user=self.users['portal']
        user.with_context(no_reset_password=True).password='isolated-fixture-only'
        self.authenticate(user.login,'isolated-fixture-only')
        path='/my/school/'+str(e.id)
        response=self.url_open(path)
        self.assertEqual(response.status_code,200)
        self.assertIn('82/100',response.text)
        self.assertIn('no-store',response.headers['Cache-Control'])
        self.assertEqual(self.url_open(path+'000').status_code,404)
        g.with_user(self.users['principal']).action_revoke()
        self.assertEqual(self.url_open(path).status_code,404)


    def test_reminder(self):
        e=self.admit()
        c=self.bill(e)
        charges=c.sudo()
        charges._cron_overdue()
        charges._cron_overdue()
        rows=self.env['gt.school.reminder'].search([('charge_id','=',c.id)])
        self.assertEqual(len(rows.activity_id),1)
        self.assertEqual(self.section.with_user(self.users['finance']).late,1)
        self.pay(c,30000)
        charges._cron_overdue()
        self.assertFalse(rows.activity_id)

    def test_overview(self):
        self.admit()
        sec=self.section.with_user(self.users['principal'])
        self.assertEqual(sec.enrolled,1)
        self.assertEqual(self.m('enrollment','principal').search_count(sec.action_enrolled()['domain']),1)
        self.assertIn('Meera',str(sec.print_values()))
        with self.assertRaises(AccessError):
            self.section.with_user(self.users['portal']).print_values()
