"""Liga a Ahiga:  python main.py   (no Render: gunicorn main:app)"""
from ahiga import config
from ahiga.app import criar_app

app = criar_app()

if __name__ == "__main__":
    print(f"Ahiga rodando em http://127.0.0.1:{config.PORTA}  (rota laranja: /laranja)")
    app.run(host="0.0.0.0", port=config.PORTA, threaded=True)
