"""move youtube cookies to account

Revision ID: 0041
Revises: 0040
"""
import json

from alembic import op
import sqlalchemy as sa

from ov_radio.services.secret_cipher import get_secret_cipher


revision = '0041'
down_revision = '0040'
branch_labels = None
depends_on = None

# The cookies were a secret setting of the module; they are the account of the server named youtube now
SETTING_KEY = 'youtube.cookies'
ACCOUNT_NAME = 'youtube'
CONNECTED = 1


def upgrade() -> None:
    connection = op.get_bind()
    settings = sa.table('settings', sa.column('key', sa.String()), sa.column('type', sa.String()),
                        sa.column('options', sa.JSON()), sa.column('value', sa.JSON()))
    accounts = sa.table('external_accounts', sa.column('user_id', sa.Integer()), sa.column('name', sa.String()),
                        sa.column('values_encrypted', sa.Text()), sa.column('status', sa.SmallInteger()),
                        sa.column('last_error', sa.Text()), sa.column('renew_at', sa.DateTime()))
    cipher = get_secret_cipher()
    stored = connection.execute(sa.select(settings.c.value).where(settings.c.key == SETTING_KEY)).first()
    if stored is not None and stored[0] not in (None, ''):
        cookies = stored[0]
        if cipher.is_encrypted(cookies):
            cookies = cipher.decrypt(cookies)
        values = {
            'cookies': cookies,
        }
        account = {
            'user_id': None,
            'name': ACCOUNT_NAME,
            'values_encrypted': cipher.encrypt(json.dumps(values)),
            'status': CONNECTED,
            'last_error': None,
            'renew_at': sa.func.now(),
        }
        connection.execute(sa.insert(accounts).values(**account))
    connection.execute(sa.delete(settings).where(settings.c.key == SETTING_KEY))


def downgrade() -> None:
    connection = op.get_bind()
    settings = sa.table('settings', sa.column('key', sa.String()), sa.column('type', sa.String()),
                        sa.column('options', sa.JSON()), sa.column('value', sa.JSON()))
    accounts = sa.table('external_accounts', sa.column('user_id', sa.Integer()), sa.column('name', sa.String()),
                        sa.column('values_encrypted', sa.Text()))
    cipher = get_secret_cipher()
    where = sa.and_(accounts.c.user_id.is_(None), accounts.c.name == ACCOUNT_NAME)
    stored = connection.execute(sa.select(accounts.c.values_encrypted).where(where)).first()
    if stored is None:
        return
    cookies = json.loads(cipher.decrypt(stored[0]))['cookies']
    setting = {
        'key': SETTING_KEY,
        'type': 'secret',
        'options': {
            'multiline': True,
        },
        'value': cipher.encrypt(cookies),
    }
    connection.execute(sa.insert(settings).values(**setting))
    connection.execute(sa.delete(accounts).where(where))
