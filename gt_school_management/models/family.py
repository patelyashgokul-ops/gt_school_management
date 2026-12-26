from odoo import models, _
from .fees import TOTALS


class Guardian(models.Model):
    _inherit = 'gt.school.guardian.link'

    def _allowed(self):
        user = self.env.user
        if not user._is_portal() or not user.active:
            return {}
        result = {}
        for school in user.sudo().company_ids:
            links = self.sudo().with_company(school)
            today = links._today()
            for link in links.search([('user_id','=',user.id),('partner_id','=',user.partner_id.id),
                    ('company_id','=',school.id),('state','=','approved'),('start','<=',today),
                    ('end','>=',today),('student_id.active','=',True)]):
                for e in links._school('enrollment').search([('company_id','=',school.id),
                        ('student_id','=',link.student_id.id),('year_id','in',link.year_ids.ids)]):
                    row = result.setdefault(e.id,dict(id=e.id,child=e.student_id.name,year=e.year_id.name,
                        school=school.name,past=e.year_id.state=='closed' or e.year_id.end<today,
                        academic=False,fees=False))
                    row['academic'] |= link.academic
                    row['fees'] |= link.fees
        return result

    def _family_page(self, selected):
        options = self._allowed()
        row = options.get(selected if selected is not None else next(iter(options),None))
        if not row:
            return {}
        e = self._school('enrollment').sudo().browse(row['id'])
        e = e.with_company(e.company_id)
        if row['academic']:
            n,d,pct = e._school('attendance.line')._summary(e)
            row.update(attendance=f'{n}/{d} · {pct}' if d else pct,results=[
                (v.snapshot['exam'],v.summary,v.percentage) for v in e._school('result.version')._latest(e)])
        if row['fees']:
            charges = e._school('charge').search([('enrollment_id','=',e.id),('company_id','=',e.company_id.id),
                                                   ('move_id.state','=','posted')])
            amounts = [c._summary() for c in charges]
            cur = e.company_id.currency_id
            row['amounts'] = {k:cur.format(sum(v[k] for v in amounts)) for k in TOTALS} if amounts else {}
            row['review'] = any(v['review'] for v in amounts)
            prior = [i for i,r in options.items() if r['fees']]
            previous = e._school('charge').search([('enrollment_id','in',prior),
                ('enrollment_id.student_id','=',e.student_id.id),('year_id.end','<',e.year_id.start),
                ('move_id.state','=','posted')])
            row['prior'] = cur.format(sum(c._summary()['outstanding'] for c in previous)) if previous else False
        return dict(options=list(options.values()),row=row)
