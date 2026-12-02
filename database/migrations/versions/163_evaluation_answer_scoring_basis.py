"""Keep the question and category weights used at submission."""
from alembic import op
import sqlalchemy as sa

revision = "163"
down_revision = "162"
branch_labels = depends_on = None


def upgrade():
    op.add_column("evaluation_answers", sa.Column("scoring_basis", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("evaluation_answers", "scoring_basis")
