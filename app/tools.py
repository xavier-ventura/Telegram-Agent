{
        "type": "function",
        "function": {
            "name": "encolar_playlist_colaborador",
            "description": "Busca una playlist en Spotify, filtra canciones por quien las añadió y las pone en la cola.",
            "parameters": {
                "type": "object",
                "properties": {
                    "nombre_playlist": {"type": "string", "description": "Nombre de la playlist."},
                    "anadido_por": {"type": "string", "description": "Usuario que añadió las canciones (ej. 'Xavi' o 'yo')."},
                    "limite": {"type": "integer", "description": "Máximo de canciones a encolar (por defecto 10)."},
                    "solo_listar": {"type": "boolean", "description": "Si es true, solo lista sin encolar."},
                },
                "required": ["nombre_playlist"],
            },
        },
    },