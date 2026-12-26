from datetime import date, datetime
from unittest.mock import patch
from psycopg2 import IntegrityError
from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError, UserError
from odoo.tests import TransactionCase, HttpCase, new_test_user
from odoo.tools import mute_logger
from .test_school import SchoolFixture


class TestExtended(SchoolFixture, TransactionCase):
    @mute_logger('odoo.sql_db')
    def test_constraints(self):
        with self.assertRaises(ValidationError):
            self.m('year').create(dict(name='Invalid',code='Z',start='2029-02-01',end='2028-01-31'))
        for code, capacity in [(' a ',1),('b',0)]:
            with self.assertRaises((IntegrityError,ValidationError)), self.env.cr.savepoint():
                self.m('section').create(dict(code=code,year_id=self.year.id,grade_id=self.grade.id,capacity=capacity))
        e=self.admit()
        with self.assertRaises((IntegrityError,ValidationError)), self.env.cr.savepoint():
            self.m('student','registrar').create(dict(number=' s-007 ',name='Other'))
        with self.assertRaises(ValidationError):
            e.student_id.write({'active':False})
        with self.assertRaises(AccessError):
            self.m('enrollment','registrar').create({'student_id':e.student_id.id})
        with self.assertRaises(ValidationError):
            self.admit('s-007','Wrong identity')
        self.assertEqual(len(self.m('enrollment','registrar').search([])),1)

    def test_admission_rollback(self):
        model=self.m('admission','registrar')
        a=model.create(dict(number='7',name='Same',section_id=self.section.id,start=self.year.start,
                            verified=True,payer_id=self.school.partner_id.id))
        a.action_review()
        with patch.object(type(a),'_transition',side_effect=RuntimeError('Rollback')):
            with self.assertRaises(RuntimeError):
                a.action_admit()
        self.assertFalse(self.m('student','registrar').search([]))
        a.action_reject()
        with self.assertRaises(ValidationError):
            a.action_admit()
        with self.assertRaises(ValidationError):
            model.create(dict(number='9',name='Same',section_id=self.section.id,start='2027-01-01',
                              payer_id=self.school.partner_id.id))

    def test_transport_withdrawal(self):
        route=self.m('route').create(dict(name='A',capacity=2,user_id=self.users['transport'].id))
        stop=self.m('stop').create(dict(route_id=route.id,name='Park',sequence=1))
        e=self.admit()
        e2=self.admit('008')
        riders=self.m('rider','registrar')
        v=dict(route_id=route.id,stop_id=stop.id,direction='return',start=e.start,end=e.end)
        r=riders.create(dict(v,enrollment_id=e.id))
        riders.create(dict(v,enrollment_id=e2.id))
        with self.assertRaises(ValidationError):
            route.write({'capacity':1})
        r.write({'end':'2026-02-01'})
        future=riders.create(dict(v,start='2026-02-02',enrollment_id=e.id))
        self.m('withdrawal','registrar').create(dict(date='2026-01-15',enrollment_id=e.id,reason='Move')).action_withdraw()
        self.assertTrue(future.cancelled)
        self.assertEqual(r.end,date(2026,1,15))
        for day,total in [('2026-01-15',2),('2026-01-16',1),('2026-02-03',1)]:
            roster=self.m('passengers','transport').create(dict(route_id=route.id,date=day,direction='return'))
            self.assertEqual(len(roster.print_values()[2]),total)
        with self.assertRaises(ValidationError):
            self.section.write({'capacity':1})

    def test_current_assignment(self):
        self.assign()
        self.admit()
        assignment=self.m('assignment').search([('role','=','class_teacher')])
        assignment.write({'end':'2026-01-02'})
        sheet=self.m('attendance.sheet','teacher')
        with self.assertRaises(ValidationError):
            sheet.create(dict(section_id=self.section.id,date='2026-01-05'))
        self.m('calendar').create(dict(name='Holiday',year_id=self.year.id,date='2026-01-01'))
        with self.assertRaises(ValidationError):
            sheet.create(dict(section_id=self.section.id,date='2026-01-01'))
        day=sheet.create(dict(section_id=self.section.id,date='2026-01-02'))
        day.write({'line_ids':[Command.update(day.line_ids.id,{'status':'present'})]})
        day.action_finalize()
        with self.assertRaises(ValidationError):
            assignment.write({'end':'2026-01-01'})
        corrections=self.m('correction','teacher')
        a,b=corrections.create([dict(line_id=day.line_ids.id,after=v,reason='Review') for v in ('absent','excused')])
        a.with_user(self.users['principal']).action_approve()
        with self.assertRaises(ValidationError):
            b.with_user(self.users['principal']).action_approve()
        b.with_user(self.users['principal']).action_deny()
        self.assertEqual(day.line_ids.status,'absent')

    def test_midnight(self):
        self.school.partner_id.tz='Asia/Kolkata'
        model=self.m('year').with_context(tz='America/New_York')
        real=fields.Date.context_today
        for minute,expected in [(29,1),(30,2)]:
            with patch.object(fields.Date,'context_today',side_effect=lambda r:real(r,datetime(2026,1,1,18,minute))):
                self.assertEqual(model._today(),date(2026,1,expected))

    def test_mixed_papers(self):
        e=self.admit()
        self.admit('S-008')
        self.assign()
        exam=self.m('exam','principal').create(dict(name='Final',section_id=e.section_id.id,date=e.start))
        sub=self.m('exam.subject','principal').create(dict(exam_id=exam.id,subject_id=self.math.id,
                                                      teacher_id=self.teacher.id,maximum=100))
        a,b=sub.mark_ids.with_user(self.users['teacher'])
        for bad in (-1,101,float('nan'),float('inf')):
            with self.assertRaises((ValueError,ValidationError,OverflowError)):
                a.write(dict(status='scored',score=bad))
        a.write(dict(status='scored',score=0))
        b.write(dict(status='absent'))
        exam.action_submit()
        version=self.m('result.version','principal')
        fn=type(version)._insert
        calls=[]
        def fail(rec,values):
            calls.append(values)
            if len(calls)==2:
                raise RuntimeError('Stop second publication')
            return fn(rec,values)
        with patch.object(type(version),'_insert',fail):
            with self.assertRaises(RuntimeError):
                exam.action_publish()
        self.assertFalse(version.search([]))
        exam.action_publish()
        self.assertEqual(set(version.search([]).mapped('percentage')),{'0%',False})
        self.assertIn('Absent',str(version.search([]).mapped('summary')))
        with self.assertRaises(ValidationError):
            exam.action_publish()

    def test_principal_summary(self):
        c=self.bill(self.admit())
        section=self.section.with_user(self.users['principal'])
        action=section.action_late()
        self.assertEqual(section.late,1)
        self.assertEqual(action['res_model'],'gt.school.due')
        self.assertEqual(self.m('due','principal').search_count(action['domain']),1)
        with self.assertRaises(AccessError):
            c.with_user(self.users['principal']).read(['cash'])
        with self.assertRaises(AccessError):
            self.m('due','teacher').search([])
        self.assertFalse(self.m('due','principal').with_company(self.other).search([]))

    def test_activity_reopen(self):
        c=self.bill(self.admit())
        c.sudo()._cron_overdue()
        other=self.users['employee']
        other.write({'group_ids':[Command.link(self.env.ref(g).id) for g in (
            'gt_school_management.group_finance','account.group_account_invoice')]})
        c.write({'owner_id':other.id})
        c.sudo()._cron_overdue()
        reminder=self.env['gt.school.reminder'].search([('charge_id','=',c.id)])
        self.assertEqual(reminder.activity_id.user_id,other)
        self.year.action_close()
        self.pay(c,30000)
        c.sudo()._cron_overdue()
        self.assertFalse(reminder.activity_id)
        c.move_id.line_ids.filtered(lambda l:l.account_type=='asset_receivable').remove_move_reconcile()
        c.sudo()._cron_overdue()
        self.assertEqual(reminder.activity_id.user_id,other)
        other.write({'active':False})
        with self.assertRaises(UserError):
            c.sudo()._cron_overdue()

    def test_overpayment_and_siblings(self):
        a=self.admit()
        b=self.admit('S-008','Nisha')
        c=self.bill(a)
        second=self.bill(b)
        self.pay(c,35000)
        self.assertEqual(c._summary()['cash'],30000)
        self.assertEqual(second._summary()['outstanding'],30000)
        self.assertEqual(second._summary()['cash'],0)
        action=c.action_receipts()
        residual=c.env['account.move.line'].search(action['domain'])
        self.assertEqual(sum(residual.mapped('amount_residual')),-5000)

    def test_native_writeoff(self):
        c=self.bill(self.admit())
        m=c.move_id
        bank=m.env['account.journal'].search([('type','=','bank'),('company_id','=',m.company_id.id)],limit=1)
        bank.inbound_payment_method_line_ids[:1].payment_account_id=bank.default_account_id
        w=m.env['account.payment.register'].with_context(active_model='account.move',active_ids=m.ids).create(
            dict(amount=28000,journal_id=bank.id,payment_difference_handling='reconcile',
                 writeoff_account_id=m.invoice_line_ids.account_id.id,writeoff_label='Adjustment'))
        w._create_payments()
        self.assertEqual(c._summary()['cash'],28000)
        self.assertEqual(c._summary()['writeoff'],2000)
        self.assertEqual(c._summary()['outstanding'],0)

    def test_refund(self):
        c=self.bill(self.admit())
        self.pay(c,30000)
        credit=c.move_id._reverse_moves()
        credit.action_post()
        bank=credit.env['account.journal'].search([('type','=','bank'),('company_id','=',credit.company_id.id)],limit=1)
        bank.outbound_payment_method_line_ids[:1].payment_account_id=bank.default_account_id
        credit.env['account.payment.register'].with_context(active_model='account.move',active_ids=credit.ids).create(
            dict(amount=30000,journal_id=bank.id))._create_payments()
        self.assertEqual(c._summary()['refund'],30000)
        self.assertEqual(c._summary()['credit'],0)

    def test_overview_scaling(self):
        self.m('section').create([dict(code='X%s'%i,year_id=self.year.id,grade_id=self.grade.id,capacity=30)
                                  for i in range(100)])
        sections=self.m('section','principal').search([])
        sections[:1]._metrics()
        before=self.env.cr.sql_log_count
        sections._metrics()
        count=self.env.cr.sql_log_count-before
        import logging
        logging.getLogger(__name__).info('Overview %d sections, %d queries',len(sections),count)
        self.assertLess(count,35)

