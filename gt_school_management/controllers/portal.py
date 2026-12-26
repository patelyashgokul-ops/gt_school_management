from odoo import http
from odoo.http import request
from odoo.addons.portal.controllers.portal import CustomerPortal


class SchoolPortal(CustomerPortal):
    def _prepare_portal_layout_values(self):
        values=super()._prepare_portal_layout_values()
        values['school_count']=len(request.env['gt.school.guardian.link']._allowed())
        return values

    @http.route(['/my/school','/my/school/<int:selected>'], type='http', auth='user',
                website=True, methods=['GET'], readonly=True)
    def school(self, selected=None, **kw):
        values=request.env['gt.school.guardian.link']._family_page(selected)
        response=(request.render('gt_school_management.family',dict(values,page_name='school'))
                  if values else request.make_response('Not found',status=404))
        response.headers['Cache-Control']='private, no-store, max-age=0'
        response.headers['Referrer-Policy']='no-referrer'
        return response

