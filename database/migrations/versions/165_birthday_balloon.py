"""Allow balloon birthday reactions on PostgreSQL."""
from alembic import op

revision = "165"
down_revision = "164"
branch_labels = depends_on = None


def upgrade():
    op.execute("ALTER TYPE birthday_reaction_emoji ADD VALUE IF NOT EXISTS 'balloon'")


def downgrade():
    # The old app cannot read balloon rows. Roll back only when none are in use.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM birthday_reactions WHERE emoji::text = 'balloon') THEN
                RAISE EXCEPTION 'Remove or replace balloon reactions before downgrading';
            END IF;
        END $$;
    """)
    op.execute("ALTER TYPE birthday_reaction_emoji RENAME TO birthday_reaction_emoji_new")
    op.execute("CREATE TYPE birthday_reaction_emoji AS ENUM ('party','cake','white_heart','blue_heart')")
    op.execute("ALTER TABLE birthday_reactions ALTER COLUMN emoji TYPE birthday_reaction_emoji USING emoji::text::birthday_reaction_emoji")
    op.execute("DROP TYPE birthday_reaction_emoji_new")
