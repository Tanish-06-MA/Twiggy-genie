from fastapi import FastAPI
from .database import test_connection
app = FastAPI(
    title="Twiggy Genie",
    description="AI-powered food ordering commerce API",
    version="1.0.0"
    )

@app.get("/")
def root():
    return {
        "message": "Twiggy Genie API is running",
        "status": "success"
    }

@app.get("/health")
def health():
    return {"status": "healthy"}

@app.get("/db-health")
def database_health():
    try:
        result = test_connection()

        return {
            "status": "connected",
            "database": "Neon PostgreSQL",
            "test_result": result
        }

    except Exception:
        return {
            "status": "error",
            "database": "connection failed"
        }