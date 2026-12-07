"""The document reader's three calls: its config, one sentence spoken, one question answered (`app/reader.py`)."""
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from .. import agent, reader

router = APIRouter(prefix="/api/reader", tags=["reader"])


@router.get("/config")
def get_config():
    return reader.config()


@router.post("/speak")
async def post_speak(body: dict):
    """One sentence as base64 WAV plus word timings. 204 when there is nothing to say or no engine could say it."""
    try:
        speed = float(body.get("speed") or 1.0)
    except (TypeError, ValueError):
        raise HTTPException(400, "speed must be a number")
    out = await reader.speak(str(body.get("text") or ""), body.get("voice"), speed)
    return out if out else Response(status_code=204)


@router.post("/ask")
async def post_ask(body: dict):
    """A quick action on a selection, answered by the small model. 503 carries the model's own reason."""
    try:
        return {"answer": await reader.ask(body)}
    except KeyError:
        raise HTTPException(400, "unknown action")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except agent.AgentError as e:
        raise HTTPException(503, str(e))
