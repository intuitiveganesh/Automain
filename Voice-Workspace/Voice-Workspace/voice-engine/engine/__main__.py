"""Run the voice engine: python -m engine. Binds 127.0.0.1:8132 unless VOICE_ENGINE_HOST/VOICE_ENGINE_PORT say
otherwise. Refuses to start, naming what is missing, when the settings are incomplete."""
import logging
import os
import sys

import uvicorn

from .api import create_app, from_env

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines name vendor account paths
    try:
        engine = from_env()
    except ValueError as error:
        sys.exit("voice-engine: " + str(error))
    logging.getLogger("voice-engine").info("starting in %s mode", engine.settings.mode)
    uvicorn.run(create_app(engine), host=os.getenv("VOICE_ENGINE_HOST", "127.0.0.1"),
                port=int(os.getenv("VOICE_ENGINE_PORT", "8132")), access_log=False)
