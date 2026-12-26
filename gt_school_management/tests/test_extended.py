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
        sections[:1].read(['late'])
        sections.invalidate_recordset(['late','enrolled','pending','unpublished','incomplete'])
        before=self.env.cr.sql_log_count
        sections.read(['late','enrolled','pending','unpublished','incomplete'])
        count=self.env.cr.sql_log_count-before
        import logging
        logging.getLogger(__name__).info('Overview %d sections, %d queries',len(sections),count)
        self.assertLess(count,35)


    def test_mixed_batch(self):
        e=self.admit()
        sibling=self.admit('S-008','Nisha')
        year=self.m('year').create(dict(name='Next',code='Y8',start='2027-01-01',end='2027-12-31'))
        target=self.m('section').create(dict(code='A',grade_id=self.grade.id,year_id=year.id,capacity=1))
        year.action_open()
        def preview(row,decision):
            p=self.m('promotion','principal').create(dict(section_id=self.section.id,decision=decision,
                enrollment_ids=[Command.set(row.ids)],reason='Review',target_id=target.id if decision=='repeated' else False))
            p.action_preview()
            return p
        a,b=preview(e,'repeated'),preview(sibling,'repeated')
        with self.assertRaises(ValidationError):
            (a|b).action_confirm_promotion()
        self.assertEqual(target._seats(),1)
        exit_row=preview(sibling,'graduated')
        (a|exit_row).action_confirm_promotion()
        self.assertEqual(e.state,'repeated')
        self.assertEqual(sibling.state,'graduated')
        self.assertEqual(target._seats(),0)
        with self.assertRaises(ValidationError):
            b.action_confirm_promotion()

    def test_authorized_years_and_children(self):
        e=self.admit()
        sibling=self.admit('S-008','Nisha')
        g=self.guardian(e)
        self.guardian(sibling)
        api=self.m('guardian.link','portal')
        self.assertEqual(set(api._allowed()),{e.id,sibling.id})
        g.with_user(self.users['principal']).action_revoke()
        self.assertEqual(set(api._allowed()),{sibling.id})
        alternate=new_test_user(self.env,login='alternate_family',groups='base.group_portal',
            email=self.users['portal'].email,context={'no_reset_password':True})
        self.assertFalse(api.with_user(alternate)._allowed())
        link=self.m('guardian.link','registrar').create(dict(student_id=e.student_id.id,
            partner_id=alternate.partner_id.id,user_id=alternate.id,relationship='Relative',start='2025-01-01',
            end='2030-12-31',year_ids=[Command.set(e.year_id.ids)],fees=True,reason='Finance only'))
        link.with_user(self.users['principal']).action_approve()
        row=api.with_user(alternate)._family_page(e.id)['row']
        self.assertIn('amounts',row)
        self.assertNotIn('attendance',row)
        self.assertFalse(api.with_user(alternate)._family_page(sibling.id))
        link.with_user(self.users['principal']).action_expire()
        self.assertFalse(api.with_user(alternate)._allowed())

    def test_tax_inclusive_and_direct_edits(self):
        e=self.admit()
        self.users['finance'].write({'group_ids':[Command.link(self.env.ref('account.group_account_manager').id)]})
        if not self.school.chart_template:
            self.env['account.chart.template'].try_loading('generic_coa',self.school,install_demo=False)
        tax=self.env['account.tax'].create(dict(name='Inclusive school tax',amount=20,amount_type='percent',
                    price_include_override='tax_included',type_tax_use='sale'))
        product=self.env['product.product'].create(dict(name='Service',type='service',taxes_id=[Command.set(tax.ids)]))
        plan=self.m('plan','finance').create(dict(name='Gross',category='Annual',period='One',
            date=e.start,year_id=e.year_id.id,grade_id=e.section_id.grade_id.id,product_id=product.id,
            term_id=self.env.ref('account.account_payment_term_immediate').id,amount=30000))
        b=self.m('billing','finance').create(dict(plan_id=plan.id,enrollment_ids=[Command.set(e.ids)]))
        b.action_generate()
        c=self.m('charge','finance').search([('enrollment_id','=',e.id)])
        self.assertEqual(c.move_id.amount_total,30000)
        self.assertEqual(c.move_id.amount_tax,5000)
        with self.assertRaises(AccessError):
            c.move_id.invoice_line_ids.write({'price_unit':100})
        with self.assertRaises(UserError):
            c.move_id.write({'partner_id':self.users['portal'].partner_id.id})
        c.move_id.action_post()
        self.pay(c,20000)
        self.assertEqual(c._summary()['outstanding'],10000)
        self.assertFalse(c.search([('review','=',True)]))

    def test_print_roles_and_company(self):
        e=self.admit()
        self.publish(e)
        result=self.m('result.version','principal').search([],limit=1)
        for role in self.users:
            if role not in ('principal','registrar'):
                for rec in [result,self.section]:
                    with self.assertRaises(AccessError):
                        rec.with_user(self.users[role]).print_values()
        with self.assertRaises(AccessError):
            result.with_company(self.other).print_values()
        self.assertIn('82',str(result.print_values()))
        self.assertFalse(self.m('result.version','principal').with_company(self.other).search([]))


class TestPortalPrivacy(SchoolFixture,HttpCase):
    def test_grants_documents(self):
        e=self.admit()
        self.guardian(e)
        c=self.bill(e)
        self.publish(e)
        user=self.users['portal']
        user.with_context(no_reset_password=True).password='fixture-only'
        invoice=c.move_id
        attachment=self.env['ir.attachment'].create(dict(name='Internal.txt',raw=b'internal-only',
            res_model='gt.school.enrollment',res_id=e.id,type='binary'))
        self.authenticate(None,None)
        self.assertNotEqual(self.url_open('/my/school',allow_redirects=False).status_code,200)
        self.authenticate(user.login,'fixture-only')
        self.assertIn('My School',self.url_open('/my').text)
        self.assertIn('82/100',self.url_open('/my/school').text)
        self.assertNotIn(b'internal-only',self.url_open('/web/content/%s'%attachment.id).content)
        self.assertNotIn('Meera',self.url_open('/my/invoices/%s'%invoice.id).text)
        self.assertNotIn('Meera',str(invoice.invoice_line_ids.mapped('name')))
        self.assertNotIn('Meera',str(invoice.sudo().message_ids.mapped('body')))
        with self.assertRaises(AccessError):
            self.m('enrollment','portal').browse(e.id).read(['name'])
        self.assertFalse(invoice.with_user(user).has_access('read'))


    def test_two_guardians_siblings_and_year_grants(self):
        first=self.admit()
        second=self.admit('S-008','Nisha')
        a=self.guardian(first)
        self.guardian(second)
        parent=self.users['portal']
        alt=new_test_user(self.env, login='second_guardian_http',groups='base.group_portal',
                            context={'no_reset_password':True},email=parent.email)
        outsider=new_test_user(self.env,login='other_school_http',groups='base.group_portal',
            company_id=self.other.id,company_ids=[Command.set(self.other.ids)],
            context={'no_reset_password':True},email=parent.email)
        for u in (parent,alt,outsider):
            u.with_context(no_reset_password=True).password='only-transaction-fixture'
        def approve(e,account,academic,fees,end='2030-01-01'):
            grant=self.m('guardian.link','registrar').create(dict(student_id=e.student_id.id,user_id=account.id,
                partner_id=account.partner_id.id,relationship='Relative',start='2025-01-01',end=end,
                year_ids=[Command.set(e.year_id.ids)],academic=academic,fees=fees,reason='Reviewed'))
            grant=grant.with_user(self.users['principal'])
            grant.action_approve()
            return grant
        approve(second,alt,True,False,'2025-12-31')
        fees=approve(first,alt,False,True)
        c=self.bill(first)
        self.pay(c,20000)
        path='/my/school/'+str(first.id)
        other='/my/school/'+str(second.id)
        self.authenticate(alt.login,'only-transaction-fixture')
        self.assertEqual(self.url_open(other).status_code,404)
        page=self.url_open(path)
        self.assertIn('10,000',page.text)
        self.assertNotIn('Published results',page.text)
        fees.action_revoke()
        self.assertEqual(self.url_open(path).status_code,404)
        approve(first,alt,True,False)
        page=self.url_open(path)
        self.assertIn('No published results',page.text)
        self.assertNotIn('Verified payments',page.text)
        self.authenticate(outsider.login,'only-transaction-fixture')
        self.assertEqual(self.url_open(path).status_code,404)
        self.assertNotIn('My School',self.url_open('/my').text)
        self.authenticate(parent.login,'only-transaction-fixture')
        self.assertIn('Nisha',self.url_open(path).text)
        self.assertIn('Meera',self.url_open(other).text)
        a.with_user(self.users['principal']).action_revoke()
        self.assertEqual(self.url_open(path).status_code,404)
        self.assertEqual(self.url_open(other).status_code,200)

