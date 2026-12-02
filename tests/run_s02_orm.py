"""Disposable local ORM run. No user Odoo config, cron, HTTP server or external IO.

Run from addon: ../../.venv/bin/python -B tests/run_s02_orm.py
Only reads PostgreSQL connection keys from the workspace config for bootstrap.
Creates a uniquely named database, never opens meli_odoo or an existing Odoo DB.
"""
import configparser
from contextlib import ExitStack
import os
from pathlib import Path
import socket
import sys
import tempfile
import traceback
import uuid
from unittest.mock import patch

import psycopg2
from psycopg2 import sql
import requests

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parents[1]
test_addon = os.environ.get('ACODE_TEST_ADDON', 'meli_oerp')
assert test_addon in ('meli_oerp', 'acode_meli_stock'), 'Only local ACode test addons are allowed'
sys.path.insert(0, str(PROJECT / 'odoo18'))
name = 'meli_s02_test_' + uuid.uuid4().hex[:12]
assert name.startswith('meli_s02_test_')
conf = configparser.ConfigParser()
conf.read(PROJECT / 'odoo18.conf')
c = conf['options']
host = c.get('db_host', 'localhost')
assert host in ('localhost', '127.0.0.1'), 'Only local PostgreSQL is allowed'
connection = dict(host=host, port=c.getint('db_port', 5432), user=c['db_user'],
                  password=c.get('db_password'), connect_timeout=5)
assert connection['port'] == 5432

def denied(*args, **kwargs):
    raise AssertionError('External network forbidden in S02 ORM tests')

original_connect = socket.socket.connect
original_getaddrinfo = socket.getaddrinfo

def local_connect(sock, address):
    if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1') and address[1] == 5432:
        return original_connect(sock, address)
    return denied()

def local_dns(host, port, *args, **kwargs):
    if host in ('localhost', '127.0.0.1', '::1') and str(port) == '5432':
        return original_getaddrinfo(host, port, *args, **kwargs)
    return denied()

admin = psycopg2.connect(dbname='postgres', **connection)
admin.autocommit = True
try:
    with admin.cursor() as cr:
        cr.execute(sql.SQL('CREATE DATABASE {} OWNER {} TEMPLATE template0 ENCODING \'UTF8\'').format(
            sql.Identifier(name), sql.Identifier(connection['user'])))
finally:
    admin.close()
print('Disposable database:', name, flush=True)
try:
    with tempfile.TemporaryDirectory(prefix='.s02-orm-', dir=ROOT / 'tests') as work, ExitStack() as stack:
        for target, attr, replacement in (
                (requests.Session, 'request', denied), (socket.socket, 'connect', local_connect),
                (socket.socket, 'connect_ex', denied), (socket.socket, 'sendto', denied),
                (socket, 'getaddrinfo', local_dns)):
            stack.enter_context(patch.object(target, attr, replacement))
        # No process started by this runner may inherit a production Odoo config.
        import odoo
        from odoo.cli import main
        from odoo.service.server import ThreadedServer
        # Odoo starts HTTP in test mode even with --no-http. These are ORM-only tests.
        stack.enter_context(patch.object(ThreadedServer, 'http_spawn', lambda self: None))
        sys.argv = ['odoo', '--config=/dev/null', '-d', name,
                    '--db_host=' + host, '--db_port=5432', '--db_user=' + connection['user'],
                    '--db_password=' + (connection['password'] or ''),
                    '--addons-path=' + ','.join(map(str, [PROJECT / 'odoo18/addons', ROOT.parent])),
                    '--data-dir=' + work, '--without-demo=all', '-i',
                    test_addon + ',sale_margin' if os.environ.get('ACODE_WITH_SALE_MARGIN') == '1' else test_addon,
                    '--test-enable', '--test-tags=' + os.environ.get('ACODE_TEST_TAGS', 'acode_s02'),
                    '--stop-after-init', '--max-cron-threads=0', '--no-http',
                    '--log-level=test', '--db-filter=^' + name + '$']
        if os.environ.get('ACODE_VALIDATE_UPGRADE') == '1':
            # Fork only before starting Odoo: no live registry/PG connection exists
            # in this parent. Each phase gets a fresh process and the same network
            # guard; only this parent owns creation/deletion of the disposable DB.
            for phase in ('install', 'seed', 'update', 'verify'):
                print('S04 PHASE:', phase, flush=True)
                pid = os.fork()
                if pid == 0:
                    code = 0
                    try:
                        if phase in ('install', 'update'):
                            if phase == 'update':
                                flag = sys.argv.index('-i')
                                update_addons = 'meli_oerp,acode_meli_stock' if test_addon == 'acode_meli_stock' else test_addon
                                sys.argv[flag:flag + 2] = ['-u', update_addons]
                            main()
                        else:
                            args = sys.argv[1:]
                            flag = args.index('-i')
                            del args[flag:flag + 2]
                            args = [a for a in args if a != '--test-enable' and not a.startswith('--test-tags=')]
                            odoo.tools.config.parse_config(args)
                            registry = odoo.modules.registry.Registry.new(name)
                            if test_addon == 'acode_meli_stock':
                                from odoo.addons.acode_meli_stock.tests.upgrade_support import seed, verify
                            else:
                                from _s04_upgrade_support import seed, verify
                            with registry.cursor() as cr:
                                env = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})
                                (seed if phase == 'seed' else verify)(env)
                                if 'acode_price' in os.environ.get('ACODE_TEST_TAGS', '').split(','):
                                    from _price_upgrade_support import seed as price_seed, verify as price_verify
                                    (price_seed if phase == 'seed' else price_verify)(env)
                    except SystemExit as exc:
                        code = exc.code if isinstance(exc.code, int) else int(bool(exc.code))
                    except BaseException:
                        traceback.print_exc()
                        code = 1
                    sys.stdout.flush()
                    sys.stderr.flush()
                    os._exit(code)
                _, status = os.waitpid(pid, 0)
                code = os.waitstatus_to_exitcode(status)
                if code:
                    raise SystemExit(code if code > 0 else 1)
                print('S04 PHASE PASSED:', phase, flush=True)
        else:
            main()
finally:
    import odoo.sql_db
    odoo.sql_db.close_all()
    admin = psycopg2.connect(dbname='postgres', **connection)
    admin.autocommit = True
    with admin.cursor() as cr:
        cr.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
    admin.close()
    print('Dropped disposable database:', name, flush=True)
