
import csv
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from backend.app.database import engine
from backend.app.models import Restaurant, Dish


ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"


def read_csv(filename):
    file_path = DATA_DIR / filename

    with open(file_path, "r", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def seed_restaurants(connection):
    restaurants = read_csv("restaurants.csv")

    records = []

    for row in restaurants:
        records.append({
            "id": row["id"],
            "name": row["name"],
            "city": row["city"],
            "cuisine": row["cuisine"],
            "description": row["description"],
            "lat": float(row["lat"]),
            "lng": float(row["lng"]),
            "rating": float(row["rating"]),
            "open_hours": row["open_hours"],
            "is_open": row["is_open"].strip().lower() == "true",
            "price_band": int(row["price_band"]),
        })

    statement = insert(Restaurant).values(records)

    statement = statement.on_conflict_do_update(
        index_elements=["id"],
        set_={key: statement.excluded[key] for key in records[0] if key != "id"},
    )

    connection.execute(statement)

    print(f"Restaurants imported: {len(records)}")


def seed_dishes(connection):
    dishes = read_csv("dishes.csv")

    records = []

    for row in dishes:
        records.append({
            "id": row["id"],
            "restaurant_id": row["restaurant_id"],
            "name": row["name"],
            "veg_type": row["veg_type"],
            "jain_friendly": row["jain_friendly"].strip().lower() == "true",
            "spice_level": int(row["spice_level"]),
            "allergens": row["allergens"].strip() or None,
            "price": int(row["price"]),
            "prep_minutes": int(row["prep_minutes"]),
            "rating": float(row["rating"]),
        })

    statement = insert(Dish).values(records)

    statement = statement.on_conflict_do_update(
        index_elements=["id"],
        set_={key: statement.excluded[key] for key in records[0] if key != "id"},
    )

    connection.execute(statement)

    print(f"Dishes imported: {len(records)}")


def seed_database():
    with engine.begin() as connection:
        seed_restaurants(connection)
        seed_dishes(connection)

    print("Dataset import completed successfully!")


if __name__ == "__main__":
    seed_database()
