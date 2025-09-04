# models/pos_order_line.py
from odoo import models, api
import json

class PosOrderLine(models.Model):
    _inherit = 'pos.order.line'

    @api.model
    def create(self, vals):
        rec = super().create(vals)
        rec.env['sync.log'].create({
            'model': rec._name,
            'record_id': rec.id,
            'operation': 'create',
            'payload': json.dumps({'id': rec.id, **vals}),
            'status': 'pending',
        })
        return rec

    def write(self, vals):
        res = super().write(vals)
        for rec in self:
            rec.env['sync.log'].create({
                'model': rec._name,
                'record_id': rec.id,
                'operation': 'write',
                'payload': json.dumps({'id': rec.id, **vals}),
                'status': 'pending',
            })
        return res

    def unlink(self):
        for rec in self:
            rec.env['sync.log'].create({
                'model': rec._name,
                'record_id': rec.id,
                'operation': 'unlink',
                'payload': '{}',
                'status': 'pending',
            })
        return super().unlink()
