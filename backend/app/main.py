from fastapi import FastAPI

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
