#!/usr/bin/env python3
"""
miniEMS FastAPI Application
Simple Hello World web application
"""

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
import os

app = FastAPI(title="miniEMS", version="1.0.0")


@app.get("/", response_class=HTMLResponse)
async def root():
    """Root endpoint - Hello World page"""
    html_content = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>miniEMS - Hello World</title>
        <style>
            body {
                font-family: Arial, sans-serif;
                display: flex;
                justify-content: center;
                align-items: center;
                height: 100vh;
                margin: 0;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            }
            .container {
                text-align: center;
                background: white;
                padding: 40px;
                border-radius: 10px;
                box-shadow: 0 10px 30px rgba(0,0,0,0.3);
            }
            h1 {
                color: #667eea;
                margin-bottom: 20px;
            }
            p {
                color: #666;
                font-size: 18px;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <h1>Hello World!</h1>
            <p>miniEMS FastAPI Application is running successfully.</p>
        </div>
    </body>
    </html>
    """
    return html_content


@app.get("/api/health")
async def health():
    """Health check endpoint"""
    return {"status": "ok", "service": "miniEMS"}


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)

