"""Load the provided dataset into an empty database. Ids are kept as given."""
import json

from sqlalchemy import func, select

from . import config
from .db import Dish, Restaurant, Session, init_db


def seed() -> None:
    with Session() as s:
        if s.scalar(select(func.count()).select_from(Restaurant)):
            return
        for row in json.loads((config.ROOT / "data" / "restaurants.json").read_text(encoding="utf-8")):
            s.add(Restaurant(**row))
        s.flush()
        for row in json.loads((config.ROOT / "data" / "dishes.json").read_text(encoding="utf-8")):
            s.add(Dish(**row))
        s.commit()


if __name__ == "__main__":
    init_db()
    seed()
    print("Seeded.")
