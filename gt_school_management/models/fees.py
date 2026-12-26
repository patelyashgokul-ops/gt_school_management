import math
from odoo import api, models, Command, _
from odoo.exceptions import AccessError
from .core import F, link, choices, require, MODULE

TOTALS = ('billed','cash','pending','adjustments','outstanding','overdue','credit')


def finance(rec):
    rec._role('finance')
    if not rec.env.su and not rec.env.user.has_group('account.group_account_invoice'):
        raise AccessError(_('Native invoicing permission required.'))


class Plan(models.Model):
    _name = 'gt.school.plan'
    _description = 'Fee plan revision'
    _inherit = 'gt.school.base'
    name = F.Char(required=True)
    year_id = link('year')
    grade_id = link('grade')
    category = F.Char(required=True)
    period = F.Char(required=True)
    date = F.Date(required=True,string='Invoice date')
    product_id = F.Many2one('product.product', required=True, ondelete='restrict', check_company=True,
                            domain=[('type','=','service')])
    term_id = F.Many2one('account.payment.term', required=True, check_company=True, ondelete='restrict')
    owner_id = F.Many2one('res.users', required=True, default=lambda self:self.env.user, ondelete='restrict')
    currency_id = F.Many2one(related='company_id.currency_id')
    amount = F.Monetary(required=True,string='Expected total including taxes')

    def _normalize(self, vals):
        vals = super()._normalize(vals)
        for key in ('category','period'):
            if key in vals:
                vals[key] = (vals[key] or '').strip().upper()
        return vals

    def _validate(self):
        finance(self)
        self.year_id._open(self.date)
        owner = self.owner_id.sudo()
        require(self.product_id.active and self.product_id.type=='service' and self.term_id.active
                and math.isfinite(self.amount) and self.currency_id.compare_amounts(self.amount,0)>0
                and self.category and self.period and self.company_id in owner.company_ids
                and owner.has_group(MODULE+'group_finance') and owner.has_group('account.group_account_invoice'),
                _('Check product, payment term, total and finance owner.'))


class Billing(models.Model):
    _name = 'gt.school.billing'
    _description = 'Review annual charges'
    _inherit = 'gt.school.base'
    _rec_name = 'plan_id'
    plan_id = link('plan')
    enrollment_ids = F.Many2many('gt.school.enrollment', required=True)
    state = choices('draft generated',default='draft')

    def _validate(self):
        plan = self.plan_id
        plan._validate()
        require(self.enrollment_ids and all(e.year_id == plan.year_id and e.section_id.grade_id == plan.grade_id
                and e.start <= plan.date <= e.end and e.payer_id.active for e in self.enrollment_ids),
                _('Check enrollment dates, payer and class.'))

    def action_generate(self):
        self._guard('finance')
        finance(self)
        require(self.state=='draft', _('Batch already generated.'))
        self._verify()
        p = self.plan_id
        with self.env.cr.savepoint():
            for e in self.enrollment_ids:
                charge = self._school('charge')
                require(not charge.search_count([('enrollment_id','=',e.id),('category','=',p.category),
                        ('period','=',p.period)]), _('Already billed for this period.'))
                c = charge._insert(dict(enrollment_id=e.id, plan_id=p.id, category=p.category,period=p.period,
                                        currency_id=p.currency_id.id, amount=p.amount))
                c._invoice()
            return self._transition('generated')


class Document(models.Model):
    _name = 'gt.school.document'
    _description = 'Original and replacement invoices'
    _inherit = 'gt.school.base'
    _rec_name = 'move_id'
    _managed = True
    _mutable = ()
    charge_id = link('charge')
    move_id = F.Many2one('account.move',required=True,index=True,ondelete='restrict')
    _invoice_key = models.Constraint('UNIQUE(move_id)', 'Invoice already bound.')


class Charge(models.Model):
    _name = 'gt.school.charge'
    _description = 'Annual fee statement'
    _inherit = 'gt.school.base'
    _rec_name = 'enrollment_id'
    _managed = True
    _mutable = ('reason',)
    enrollment_id = link('enrollment',readonly=True)
    year_id = F.Many2one(related='enrollment_id.year_id',store=True)
    plan_id = link('plan',readonly=True)
    category = F.Char(required=True,readonly=True)
    period = F.Char(required=True,readonly=True)
    amount = F.Monetary(required=True,readonly=True)
    currency_id = F.Many2one('res.currency',required=True,readonly=True)
    move_id = F.Many2one('account.move',ondelete='restrict',readonly=True)
    reason = F.Text(string='Replacement reason')
    billed = F.Monetary(compute='_amounts')
    cash = F.Monetary(compute='_amounts',string='Verified payments')
    pending = F.Monetary(compute='_amounts')
    adjustments = F.Monetary(compute='_amounts')
    outstanding = F.Monetary(compute='_amounts')
    overdue = F.Monetary(compute='_amounts')
    credit = F.Monetary(compute='_amounts',string='Unapplied credit')
    review = F.Boolean(compute='_amounts')
    _charge_key = models.Constraint('UNIQUE(enrollment_id,category,period)', 'Duplicate charge.')

    def _invoice(self):
        p = self.plan_id
        p._validate()
        m = self.env['account.move'].with_context({},allowed_company_ids=[self.company_id.id]).create({
            'move_type':'out_invoice','partner_id':self.enrollment_id.payer_id.id,'company_id':self.company_id.id,
            'currency_id':self.currency_id.id,'invoice_date':p.date,'invoice_payment_term_id':p.term_id.id,
            'invoice_line_ids':[Command.create(dict(product_id=p.product_id.id,quantity=1,
                name=p.product_id.display_name,price_unit=self.amount))]})
        # Convert the approved gross total to the unit price expected by native taxes.
        line = m.invoice_line_ids
        if m.amount_total and self.currency_id.compare_amounts(m.amount_total,self.amount):
            line.price_unit = self.amount * self.amount / m.amount_total
        self._set(move_id=m.id)
        self._school('document')._insert(dict(move_id=m.id,charge_id=self.id))
        self._check_move(m)

    def _check_move(self, m):
        p = self.plan_id
        line = m.invoice_line_ids
        require(self.move_id==m and self.company_id==m.company_id==self.env.company and
            m.move_type=='out_invoice' and m.partner_id==self.enrollment_id.payer_id and
            m.currency_id==self.currency_id==self.company_id.currency_id and m.invoice_date==p.date
            and m.invoice_payment_term_id==p.term_id and len(line)==1 and line.product_id==p.product_id
            and line.quantity==1 and not self.currency_id.compare_amounts(m.amount_total,self.amount),
            _('Invoice does not match the approved charge.'))

    def action_replace(self):
        self._guard('finance')
        finance(self)
        require(self.move_id.state=='cancel' and (self.reason or '').strip(), _('Cancel first and specify why.'))
        with self.env.cr.savepoint():
            self._event(_('Replaced invoice %s',self.move_id.id), self.reason)
            self._invoice()
            self._set(reason=False)
        return True

    def _due_lines(self, today):
        return self.move_id.line_ids.filtered(lambda l:l.move_id.state=='posted' and
            l.account_type=='asset_receivable' and l.amount_residual>0 and l.date_maturity and l.date_maturity<today)

    def _summary(self):
        self.ensure_one()
        m = self.move_id
        vals = dict.fromkeys(TOTALS,0.0)
        vals['review'] = m.state!='posted'
        if m.state=='posted':
            vals.update(billed=m.amount_total,outstanding=m.amount_residual,
                        overdue=sum(self._due_lines(self._today()).mapped('amount_residual')))
            for partial, amount, other in m._get_reconciled_invoices_partials()[0]:
                move = other.move_id
                pay = move.origin_payment_id
                if move.move_type=='out_refund':
                    key='adjustments'
                elif move.statement_line_id:
                    key='cash'
                elif pay and pay.payment_type=='inbound' and pay.currency_id==self.currency_id and not pay._seek_for_lines()[2]:
                    key='cash' if pay.is_matched else 'pending'
                else:
                    vals['review']=True
                    key='adjustments'
                vals[key]+=partial.amount
            vals['credit']=sum(m.reversal_move_ids.filtered(lambda r:r.state=='posted').mapped('amount_residual'))
            vals['review'] |= bool(vals['credit'] or vals['pending'])
        return vals

    def _amounts(self):
        finance(self)
        for c in self:
            for key,val in c._summary().items():
                c[key]=val


def bindings(moves):
    if not moves:
        return []
    return moves.env['gt.school.document'].sudo().search([('move_id','in',moves.ids)])


class Move(models.Model):
    _inherit = 'account.move'

    def _school_check(self):
        for reverse in self.filtered('reversed_entry_id'):
            for doc in bindings(reverse.reversed_entry_id):
                finance(doc.charge_id.with_env(self.env))
                original = doc.move_id
                require(reverse.move_type=='out_refund' and reverse.partner_id==original.partner_id
                        and reverse.company_id==original.company_id==self.env.company
                        and reverse.currency_id==original.currency_id,
                        _('Check school credit note identity and currency.'))
        for doc in bindings(self):
            finance(doc.charge_id.with_env(self.env))
            doc.charge_id._check_move(doc.move_id)

    def _post(self, soft=True):
        self._school_check()
        return super()._post(soft=soft)

    def copy_data(self, default=None):
        if bindings(self) and not (default and default.get('move_type')=='out_refund' and
                default.get('reversed_entry_id') in self.ids):
            raise AccessError(_('Use the school replacement process.'))
        return super().copy_data(default)

    def write(self, vals):
        check = {'partner_id','company_id','currency_id','invoice_date','invoice_payment_term_id',
                 'invoice_line_ids','line_ids','move_type','state'} & vals.keys()
        if 'reversed_entry_id' in vals and (bindings(self.reversed_entry_id) or
                (vals['reversed_entry_id'] and bindings(self.browse(vals['reversed_entry_id'])))):
            raise AccessError(_('School credit references cannot be changed.'))
        if check and (bindings(self) or bindings(self.reversed_entry_id)):
            with self.env.cr.savepoint():
                result = super().write(vals)
                self._school_check()
                return result
        return super().write(vals)


class MoveLine(models.Model):
    _inherit = 'account.move.line'

    def write(self, vals):
        if {'move_id','product_id','price_unit','quantity','tax_ids','discount','account_id','date_maturity',
            'balance','debit','credit','amount_currency','partner_id','currency_id'} & vals.keys():
            if bindings(self.move_id) or (vals.get('move_id') and bindings(self.env['account.move'].browse(vals['move_id']))):
                raise AccessError(_('School invoice lines are frozen.'))
        return super().write(vals)

    def unlink(self):
        if bindings(self.move_id):
            raise AccessError(_('School invoice lines are frozen.'))
        return super().unlink()

    @api.model_create_multi
    def create(self, vals_list):
        with self.env.cr.savepoint(flush=False):
            lines = super().create(vals_list)
            if bindings(lines.move_id):
                raise AccessError(_('School invoice lines are frozen.'))
        return lines
