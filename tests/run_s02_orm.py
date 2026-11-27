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
import uuid
from unittest.mock import patch

import psycopg2
from psycopg2 import sql
import requests

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parents[1]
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
                    'meli_oerp,sale_margin' if os.environ.get('ACODE_WITH_SALE_MARGIN') == '1' else 'meli_oerp',
                    '--test-enable', '--test-tags=' + os.environ.get('ACODE_TEST_TAGS', 'acode_s02'),
                    '--stop-after-init', '--max-cron-threads=0', '--no-http',
                    '--log-level=test', '--db-filter=^' + name + '$']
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
