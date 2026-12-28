"""Model lifecycle commands.

    python -m app.mlops.cli list
    python -m app.mlops.cli train-ranker [--min-incidents 40]
    python -m app.mlops.cli train-detectors
    python -m app.mlops.cli promote <model-id>
    python -m app.mlops.cli rollback <kind> [--env <env-id>] [--scope <service>]
    python -m app.mlops.cli dataset

In Docker: docker compose --profile ml run --rm trainer app.mlops.cli <command>
"""

import argparse
import json
import uuid

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.mlops import ranker_training, registry
from app.models import ModelVersion, utcnow
from app.observability import configure_logging
from app.workers.pipeline import train_models


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show registered models")
    sub.add_parser("dataset", help="describe the labelled root-cause dataset")
    ranker = sub.add_parser("train-ranker", help="train a candidate learned ranker (never auto-promoted)")
    ranker.add_argument("--min-incidents", type=int, default=ranker_training.MIN_INCIDENTS)
    sub.add_parser("train-detectors", help="train per-service Isolation Forests that are due")
    promote = sub.add_parser("promote", help="promote a candidate or archived model to production")
    promote.add_argument("model_id", type=uuid.UUID)
    rollback = sub.add_parser("rollback", help="restore the previously promoted model")
    rollback.add_argument("kind", choices=["isolation_forest", "rca_ranker"])
    rollback.add_argument("--env", type=uuid.UUID, default=None)
    rollback.add_argument("--scope", default="")
    args = parser.parse_args()
    configure_logging("mlops")

    with SessionLocal() as db:
        if args.command == "list":
            for m in db.scalars(select(ModelVersion).order_by(ModelVersion.created_at.desc()).limit(200)):
                print(f"{m.id}  {m.stage:<10} {m.kind:<17} {m.scope or '-':<16} {m.version}  rows={m.training_rows}  {json.dumps(m.metrics)}")
        elif args.command == "dataset":
            data = ranker_training.build_dataset(db)
            print(json.dumps({"labelled_incidents": len(data.incident_ids), "candidate_rows": sum(len(r) for r in data.groups.values()), "dataset_version": data.version}, indent=2))
        elif args.command == "train-ranker":
            print(json.dumps(ranker_training.train(db, min_incidents=args.min_incidents), indent=2))
            db.commit()
        elif args.command == "train-detectors":
            print(json.dumps(train_models(db, utcnow(), settings.agg_bucket_seconds), indent=2, default=str))
        elif args.command == "promote":
            model = db.get(ModelVersion, args.model_id)
            if model is None:
                parser.error("model not found")
            registry.promote(db, model, note="promoted from CLI")
            db.commit()
            print(f"{model.version} is now production for kind={model.kind} scope={model.scope or '-'}")
        elif args.command == "rollback":
            restored = registry.rollback(db, args.kind, args.env, args.scope)
            db.commit()
            print(f"restored {restored.version}" if restored else "no earlier model to roll back to")


if __name__ == "__main__":
    main()
