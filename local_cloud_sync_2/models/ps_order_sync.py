import xmlrpc.client
import logging
from odoo import models, api, fields

_logger = logging.getLogger(__name__)

# ====== REMOTE (destination) ======
REMOTE_URL = "http://136.244.106.228:7070"
REMOTE_DB = "stagingdb_test"
REMOTE_USERNAME = "admin1"
REMOTE_PASSWORD = "$imple123@"

class PosOrder(models.Model):
    _inherit = 'pos.order'

    # Optional tracking fields (handy in chatter / debugging)
    remote_uid = fields.Char(string="Remote POS ID")
    remote_sync_state = fields.Selection([
        ("never", "Never"), ("pending", "Pending"),
        ("done", "Done"), ("error", "Error"),
    ], default="never")
    remote_last_error = fields.Text()

    # ---------- CORE ----------
    def _connect_remote(self):
        """Connect to remote Odoo and return uid, models"""
        _logger.info("🔌 Connecting to remote Odoo at %s", REMOTE_URL)
        common = xmlrpc.client.ServerProxy(f"{REMOTE_URL}/xmlrpc/2/common")
        uid = common.authenticate(REMOTE_DB, REMOTE_USERNAME, REMOTE_PASSWORD, {})
        if not uid:
            _logger.error("❌ Remote authentication failed for DB: %s, user: %s", REMOTE_DB, REMOTE_USERNAME)
            raise Exception("Remote authentication failed.")
        _logger.info("✅ Connected to remote Odoo. UID: %s", uid)
        models_rpc = xmlrpc.client.ServerProxy(f"{REMOTE_URL}/xmlrpc/2/object")
        return uid, models_rpc

    def _sync_to_remote(self):
        """Create or update POS order in remote server"""
        _logger.info("🚀 Starting POS sync for orders: %s", self.ids)
        uid, remote_models = self._connect_remote()

        for order in self:
            _logger.info("🧾 Syncing POS order: %s", order.name)
            self.write({"remote_sync_state": "pending"})
            values = {
                'name': order.name,
                'pos_reference': order.pos_reference or order.name,
                'date_order': order.date_order.strftime("%Y-%m-%d %H:%M:%S") if order.date_order else False,
                'amount_total': order.amount_total,
                'amount_tax': order.amount_tax,
                'amount_paid': order.amount_paid,
                'state': order.state,
                'payment_state': order.payment_state,
                'partner_id': order.partner_id.id if order.partner_id else False,
                'user_id': order.user_id.id if order.user_id else False,
                'company_id': order.company_id.id if order.company_id else False,
            }
            _logger.debug("📝 POS header values: %s", values)

            # ---- find remote order (prefer pos_reference) ----
            search_domain = []
            if order.pos_reference:
                search_domain = [('pos_reference', '=', order.pos_reference)]
            else:
                search_domain = [('name', '=', order.name)]

            remote_ids = remote_models.execute_kw(
                REMOTE_DB, uid, REMOTE_PASSWORD,
                'pos.order', 'search', [ [tuple(d) for d in search_domain] ], {'limit': 1}
            )
            _logger.info("🔍 Remote POS search: %s", remote_ids)

            if remote_ids:
                remote_order_id = remote_ids[0]
                _logger.info("✏️ Updating remote POS ID: %s", remote_order_id)

                # Delete remote lines
                remote_line_ids = remote_models.execute_kw(
                    REMOTE_DB, uid, REMOTE_PASSWORD,
                    'pos.order.line', 'search',
                    [[('order_id', '=', remote_order_id)]]
                )
                if remote_line_ids:
                    remote_models.execute_kw(
                        REMOTE_DB, uid, REMOTE_PASSWORD,
                        'pos.order.line', 'unlink', [remote_line_ids]
                    )
                    _logger.info("🗑️ Deleted %d old lines", len(remote_line_ids))

                # Delete remote payments
                remote_pay_ids = remote_models.execute_kw(
                    REMOTE_DB, uid, REMOTE_PASSWORD,
                    'pos.payment', 'search',
                    [[('pos_order_id', '=', remote_order_id)]]
                )
                if remote_pay_ids:
                    remote_models.execute_kw(
                        REMOTE_DB, uid, REMOTE_PASSWORD,
                        'pos.payment', 'unlink', [remote_pay_ids]
                    )
                    _logger.info("🗑️ Deleted %d old payments", len(remote_pay_ids))

                # Update order header
                remote_models.execute_kw(
                    REMOTE_DB, uid, REMOTE_PASSWORD,
                    'pos.order', 'write', [[remote_order_id], values]
                )
                _logger.info("✅ Updated remote POS header")

                # Add fresh lines
                for l in order.lines:
                    if l.product_id:
                        line_vals = {
                            'order_id': remote_order_id,
                            'product_id': l.product_id.id,
                            'qty': l.qty,
                            'price_unit': l.price_unit,
                            'discount': l.discount,
                            # taxes are recomputed remotely; include if you want strict match:
                            # 'tax_ids': [(6, 0, [t.id for t in l.tax_ids_after_fiscal_position])],
                        }
                        remote_models.execute_kw(
                            REMOTE_DB, uid, REMOTE_PASSWORD,
                            'pos.order.line', 'create', [line_vals]
                        )

                # Add payments
                for p in order.payment_ids:
                    pay_vals = {
                        'pos_order_id': remote_order_id,
                        'amount': p.amount,
                        'name': p.name or order.name,
                        'payment_date': p.payment_date and p.payment_date.strftime("%Y-%m-%d %H:%M:%S"),
                        'payment_method_id': p.payment_method_id.id if p.payment_method_id else False,
                    }
                    remote_models.execute_kw(
                        REMOTE_DB, uid, REMOTE_PASSWORD,
                        'pos.payment', 'create', [pay_vals]
                    )

                order.message_post(body=f"✏️ Remote POS updated (ID: {remote_order_id})")
                order.write({"remote_uid": str(remote_order_id), "remote_sync_state": "done", "remote_last_error": False})

            else:
                _logger.info("🆕 Creating new remote POS: %s", order.name)

                # Prepare one2many commands for fresh create
                line_cmds = []
                for l in order.lines:
                    if l.product_id:
                        line_cmds.append((0, 0, {
                            'product_id': l.product_id.id,
                            'qty': l.qty,
                            'price_unit': l.price_unit,
                            'discount': l.discount,
                            # 'tax_ids': [(6, 0, [t.id for t in l.tax_ids_after_fiscal_position])],
                        }))

                pay_cmds = []
                for p in order.payment_ids:
                    pay_cmds.append((0, 0, {
                        'amount': p.amount,
                        'name': p.name or order.name,
                        'payment_date': p.payment_date and p.payment_date.strftime("%Y-%m-%d %H:%M:%S"),
                        'payment_method_id': p.payment_method_id.id if p.payment_method_id else False,
                    }))

                values['lines'] = line_cmds
                values['payment_ids'] = pay_cmds
                _logger.debug("📝 New POS values: %s", values)

                remote_id = remote_models.execute_kw(
                    REMOTE_DB, uid, REMOTE_PASSWORD,
                    'pos.order', 'create', [values]
                )
                _logger.info("✅ Created remote POS with ID: %s", remote_id)
                order.message_post(body=f"✅ Remote POS created (ID: {remote_id})")
                order.write({"remote_uid": str(remote_id), "remote_sync_state": "done", "remote_last_error": False})

    # ---------- HOOKS ----------
    @api.model
    def create(self, vals):
        _logger.info("📥 Creating local POS with vals: %s", vals)
        rec = super().create(vals)
        try:
            rec._sync_to_remote()
        except Exception as e:
            _logger.exception("❌ Remote POS sync failed on create")
            rec.message_post(body=f"❌ Remote POS sync failed: {e}")
            rec.write({"remote_sync_state": "error", "remote_last_error": str(e)})
        return rec

    def write(self, vals):
        _logger.info("✏️ Writing to POS %s with vals: %s", self.ids, vals)
        res = super().write(vals)
        try:
            self._sync_to_remote()
        except Exception as e:
            _logger.exception("❌ Remote POS sync failed on write")
            self.message_post(body=f"❌ Remote POS sync failed: {e}")
            self.write({"remote_sync_state": "error", "remote_last_error": str(e)})
        return res
