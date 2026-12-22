from flask import Flask
from config import Config
from app.models import db

def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)

    # Register Blueprints
    from app.routes.dashboard import dashboard_bp
    from app.routes.obat import obat_bp
    from app.routes.subunit import subunit_bp
    from app.routes.transaksi import transaksi_bp
    from app.routes.lplpo import lplpo_bp
    from app.routes.pos import pos_bp
    from app.routes.pegawai import pegawai_bp
    from app.routes.penyesuaian import penyesuaian_bp
    from app.routes.stok_opname import stok_opname_bp
    from app.routes.auth import auth_bp
    from app.routes.permintaan import permintaan_bp
    from app.routes.webhook import webhook_bp

    app.register_blueprint(dashboard_bp)
    app.register_blueprint(obat_bp)
    app.register_blueprint(subunit_bp)
    app.register_blueprint(transaksi_bp)
    app.register_blueprint(lplpo_bp)
    app.register_blueprint(pos_bp)
    app.register_blueprint(pegawai_bp)
    app.register_blueprint(penyesuaian_bp)
    app.register_blueprint(stok_opname_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(permintaan_bp)
    app.register_blueprint(webhook_bp)

    @app.before_request
    def check_authentication():
        from flask import request, redirect, url_for, session, jsonify, flash
        public_endpoints = {'auth.login', 'static', 'webhook.handle_webhook'}
        if not request.endpoint or request.endpoint in public_endpoints:
            return

        wants_json = request.is_json or request.headers.get('Accept', '').startswith('application/json')

        if not session.get('user_id'):
            if wants_json:
                return jsonify({'status': 'error', 'message': 'Unauthorized'}), 401
            return redirect(url_for('auth.login'))

        shared_auth_endpoints = {'auth.logout', 'auth.change_password', 'auth.switch_account'}
        subunit_endpoints = {'auth.unit_dashboard', 'permintaan.list_saya', 'permintaan.buat_permintaan'}

        if session.get('role') != 'Admin' and request.endpoint not in (shared_auth_endpoints | subunit_endpoints):
            if wants_json:
                return jsonify({'status': 'error', 'message': 'Akses khusus Admin Farmasi.'}), 403
            flash('Anda tidak memiliki akses ke halaman tersebut.', 'warning')
            return redirect(url_for('auth.unit_dashboard'))

    # Context Processors & Custom Template Filters
    @app.template_filter('currency')
    def currency_filter(value):
        try:
            return f"Rp {float(value):,.0f}".replace(',', '.')
        except (ValueError, TypeError):
            return "Rp 0"

    @app.template_filter('number')
    def number_filter(value):
        try:
            return f"{int(value):,}".replace(',', '.')
        except (ValueError, TypeError):
            return "0"

    @app.context_processor
    def inject_url_for_other_page():
        from datetime import date
        from flask import request, url_for, session
        from app.models import User

        def url_for_other_page(page):
            args = dict(request.view_args or {})
            args.update(request.args.to_dict())
            args['page'] = page
            return url_for(request.endpoint, **args)

        allow_quick_switch = bool(app.config.get('ALLOW_QUICK_SWITCH'))
        all_users = []
        if allow_quick_switch and (session.get('role') == 'Admin' or session.get('original_admin_id')):
            try:
                all_users = User.query.order_by(User.role.asc(), User.id.asc()).all()
            except Exception:
                all_users = []

        return dict(
            url_for_other_page=url_for_other_page,
            all_users=all_users,
            allow_quick_switch=allow_quick_switch,
            current_year=date.today().year,
        )

    with app.app_context():
        db.create_all()

    return app
