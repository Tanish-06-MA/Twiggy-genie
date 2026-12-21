
from backend.app.database import Base, engine
from backend.app.models import Restaurant, Dish


def create_tables():
    Base.metadata.create_all(bind=engine)
    print("Database tables created successfully!")


if __name__ == "__main__":
    create_tables()
