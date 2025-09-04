# models/pos_order.py
from odoo import models, api
from datetime import datetime, date
import json

def _json_safe(v):
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, dict):
        return {k: _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_safe(x) for x in v]
    return v

class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def create(self, vals):
        rec = super().create(vals)
        # keep payload small but useful; include basic header + lines
        payload = {
            'id': rec.id,
            'name': rec.name,
            'session_id': rec.session_id.id if rec.session_id else False,
            'user_id': rec.user_id.id if rec.user_id else False,
            'company_id': rec.company_id.id if rec.company_id else False,
            'pos_reference': rec.pos_reference,
            'date_order': rec.date_order and rec.date_order.strftime("%Y-%m-%d %H:%M:%S"),
            'amount_total': rec.amount_total,
            'amount_tax': rec.amount_tax,
            'amount_paid': rec.amount_paid,
            'partner_id': rec.partner_id.id if rec.partner_id else False,
            'state': rec.state,
            'payment_state': rec.payment_state,
            'lines': [
                {
                    'id': l.id,
                    'product_id': l.product_id.id,
                    'qty': l.qty,
                    'price_unit': l.price_unit,
                    'discount': l.discount,
                    'price_subtotal': l.price_subtotal,
                    'price_subtotal_incl': l.price_subtotal_incl,
                    # include account/analytic if you need them
                    'tax_ids': [t.id for t in l.tax_ids_after_fiscal_position],
                } for l in rec.lines
            ],
            'payment_ids': [
                {
                    'id': p.id,
                    'amount': p.amount,
                    'payment_method_id': p.payment_method_id.id if p.payment_method_id else False,
                    'payment_date': p.payment_date and p.payment_date.strftime("%Y-%m-%d %H:%M:%S"),
                    'name': p.name,
                } for p in rec.payment_ids
            ],
        }
        rec.env['sync.log'].create({
            'model': rec._name,
            'record_id': rec.id,
            'operation': 'create',
            'payload': json.dumps(_json_safe(payload)),
            'status': 'pending',  # let your cron/sender move it to done
        })
        return rec

    def write(self, vals):
        res = super().write(vals)
        for rec in self:
            # keep write payload small: changed vals + id
            payload = {'id': rec.id, **vals}
            rec.env['sync.log'].create({
                'model': rec._name,
                'record_id': rec.id,
                'operation': 'write',
                'payload': json.dumps(_json_safe(payload)),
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
