"""Launch the PolyBot dashboard at http://127.0.0.1:8080 (localhost only)."""
import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "dashboard.server:app",
        host="127.0.0.1",
        port=8080,
        reload=True,
        reload_dirs=["dashboard", "scripts"],
    )
