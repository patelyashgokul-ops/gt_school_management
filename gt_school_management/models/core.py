from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

PREFIX = 'gt.school.'
MODULE = 'gt_school_management.'
F = fields


def require(ok, message):
    if not ok:
        raise ValidationError(message)


def link(model, **kw):
    return F.Many2one(PREFIX + model, required=True, ondelete='restrict', index=True, **kw)


def choices(words, **kw):
    return F.Selection([(x, x.replace('_', ' ').title()) for x in words.split()], required=True, **kw)


class School(models.AbstractModel):
    _name = 'gt.school.base'
    _description = 'School record'
    _check_company_auto = True
    _managed = False
    _protected = ()
    _mutable = None
    company_id = F.Many2one('res.company', required=True, index=True, default=lambda s: s.env.company,
                            ondelete='restrict', readonly=True)

    def _school(self, name):
        return self.env[PREFIX + name]

    def _today(self):
        return F.Date.context_today(self.with_context(tz=self.env.company.partner_id.tz or 'UTC'))

    def _role(self, *roles):
        if not self.env.su and not any(self.env.user.has_group(MODULE + 'group_' + r) for r in roles):
            raise AccessError(_('School role required.'))

    def _serialize(self):
        # Write a new tuple so competing repeatable-read transactions retry with a fresh snapshot.
        self.env.cr.execute('UPDATE res_company SET id=id WHERE id=%s', [self.env.company.id])

    def _guard(self, *roles):
        self.ensure_one()
        self._role(*roles)
        self.check_access('read')
        self._serialize()
        self.invalidate_recordset()
        require(self.company_id == self.env.company, _('Switch to the correct school.'))
        return self

    def _event(self, change, reason=None):
        self.ensure_one()
        self._school('event')._insert(dict(actor_id=self.env.uid, resource=self._name,
                                           record_id=self.id, name=change, reason=reason))

    def _transition(self, state, audit_reason=None, **vals):
        self._event('%s → %s' % (self.state, state), audit_reason)
        self._set(state=state, **vals)
        return True

    def _set(self, **vals):
        return super(School, self.sudo()).write(vals)

    def _insert(self, vals):
        # Private workflow writes remove client-supplied defaults.
        clean = self.sudo().with_context({}, allowed_company_ids=[self.env.company.id])
        return super(School, clean).create(dict(vals, company_id=self.env.company.id)).with_env(self.env)

    def _validate(self):
        pass

    def _verify(self):
        for rec in self:
            require(rec.company_id == self.env.company, _('Wrong school.'))
            for key, field in rec._fields.items():
                if not self._managed and field.type in ('many2one', 'many2many') and field.comodel_name.startswith(PREFIX) and not field.related:
                    targets = rec[key]
                    targets.check_access('read')
                    require(all(t.company_id == rec.company_id for t in targets), _('Incompatible school.'))
            rec._validate()

    def _normalize(self, vals):
        vals = dict(vals)
        for key in ('code', 'number'):
            if key in vals:
                vals[key] = (vals[key] or '').strip().upper()
                require(vals[key], _('Enter a code or admission number.'))
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access('create')
        if self._managed:
            raise AccessError(_('Use the workflow action.'))
        self._serialize()
        batch = []
        for vals in vals_list:
            vals = self._normalize(self._add_missing_default_values(vals))
            for key, value in vals.items():
                field=self._fields.get(key)
                if field and field.type=='one2many' and value:
                    raise AccessError(_('Save the record before editing its detail lines.'))
                if field and field.type=='many2many' and field.comodel_name.startswith(PREFIX) and value:
                    require(all(isinstance(v,(tuple,list)) and v[0] in (4,6) for v in value),
                            _('Select existing records only.'))
            for key in self._protected:
                if vals.get(key):
                    raise AccessError(_('Workflow fields are protected.'))
            if 'state' in self._fields:
                require(vals.get('state', 'draft') == 'draft', _('Start in draft.'))
            batch.append(vals)
        with self.env.cr.savepoint():
            records = super().create(batch)
            records._verify()
            return records

    def _before(self, vals):
        pass

    def write(self, vals):
        self.check_access('write')
        self._serialize()
        vals = self._normalize(vals)
        for key, value in vals.items():
            field=self._fields.get(key)
            if field and field.type=='many2many' and field.comodel_name.startswith(PREFIX) and value:
                require(all(isinstance(v,(tuple,list)) and v[0] in (3,4,5,6) for v in value),
                        _('Select existing records only.'))
        if set(vals).intersection(('state', 'company_id', *self._protected)) or (
                self._mutable is not None and set(vals).difference(self._mutable)):
            raise AccessError(_('Protected school field.'))
        with self.env.cr.savepoint():
            for rec in self:
                rec._before(vals)
            result = super().write(vals)
            self._verify()
            return result

    def unlink(self):
        self.check_access('unlink')
        self._serialize()
        for rec in self:
            require(rec._name in (PREFIX+'grade', PREFIX+'section', PREFIX+'subject', PREFIX+'year')
                    and getattr(rec, 'state', 'draft') == 'draft', _('Keep historical records.'))
            rec._before({'unlink': True})
        return super().unlink()


class Event(models.Model):
    _name = 'gt.school.event'
    _description = 'School audit event'
    _inherit = 'gt.school.base'
    _managed = True
    _mutable = ()
    _order = 'id desc'
    actor_id = F.Many2one('res.users', required=True, ondelete='restrict')
    resource = F.Char(required=True)
    record_id = F.Integer(required=True)
    name = F.Char(required=True)
    reason = F.Text()


class Label(models.AbstractModel):
    _name = 'gt.school.label'
    _description = 'Academic label'
    _inherit = 'gt.school.base'
    name = F.Char(required=True)
    code = F.Char(required=True)
    _unique_code = models.Constraint('UNIQUE(company_id,code)', 'Code already used in this school.')

    def _before(self, vals):
        if {'name','code','sequence','unlink'} & vals.keys():
            for model, key in self._uses:
                if PREFIX+model in self.env and self._school(model).sudo().search_count([(key,'=',self.id)]):
                    raise ValidationError(_('This label is already referenced.'))


class Year(models.Model):
    _name = 'gt.school.year'
    _description = 'Academic year'
    _inherit = 'gt.school.label'
    _order = 'start desc'
    _uses = [('section','year_id'), ('plan','year_id'), ('calendar','year_id')]
    start = F.Date(required=True)
    end = F.Date(required=True)
    state = choices('draft open closed', default='draft', readonly=True)
    weekdays = F.Char(default='12345', required=True, help='ISO weekdays, Monday 1 through Sunday 7')

    def _validate(self):
        require(self.start <= self.end and set(self.weekdays) <= set('1234567'), _('Check dates and weekdays.'))
        require(not self.sudo().search_count([('company_id','=',self.company_id.id), ('id','!=',self.id),
                ('start','<=',self.end), ('end','>=',self.start)]), _('Academic years overlap.'))

    def _before(self, vals):
        require(self.state == 'draft', _('Only draft years can change.'))
        super()._before(vals)

    def _open(self, start=None, end=None):
        require(self.state == 'open' and self.company_id == self.env.company, _('An open school year is required.'))
        if start:
            require(self.start <= start <= (end or start) <= self.end, _('Outside academic dates.'))

    def action_open(self):
        self._guard('admin','principal')
        require(self.state == 'draft', _('Expected draft year.'))
        self._validate()
        return self._transition('open')

    def action_close(self):
        self._guard('principal','admin')
        self._open()
        return self._transition('closed')


class Grade(models.Model):
    _name = 'gt.school.grade'
    _description = 'Grade'
    _inherit = 'gt.school.label'
    _uses = [('section','grade_id'), ('plan','grade_id')]
    _order = 'sequence, id'
    sequence = F.Integer(default=10)
    active = F.Boolean(default=True)


class Subject(models.Model):
    _name = 'gt.school.subject'
    _description = 'School subject'
    _inherit = 'gt.school.label'
    _uses = [('assignment','subject_id'), ('exam.subject','subject_id')]


class Section(models.Model):
    _name = 'gt.school.section'
    _description = 'Class section'
    _inherit = 'gt.school.base'
    _mutable = ('capacity',)
    name = F.Char(compute='_compute_name', store=True)
    code = F.Char(required=True)
    year_id = link('year')
    grade_id = link('grade')
    capacity = F.Integer(required=True)
    _unique_class = models.Constraint('UNIQUE(year_id,grade_id,code)', 'Section already exists.')
    _positive = models.Constraint('CHECK(capacity>0)', 'Capacity must be positive.')

    @api.depends('year_id.name','grade_id.name','code')
    def _compute_name(self):
        for r in self:
            r.name = f'{r.year_id.name} / {r.grade_id.name} {r.code}'

    def _validate(self):
        require(self.year_id.state != 'closed' and self.grade_id.active, _('Inactive grade or closed year.'))

    def _before(self, vals):
        require(self.year_id.state != 'closed' and ('unlink' not in vals or self.year_id.state == 'draft'),
                _('Section is protected.'))


