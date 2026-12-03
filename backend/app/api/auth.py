from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from .. import auth, database, models, schemas
from ..utils import logging as activity_log

router = APIRouter()


@router.post("/login", response_model=schemas.User)
def login(credentials: schemas.LoginRequest, response: Response, db: Session = Depends(database.get_db)):
    user = auth.authenticate(db, credentials.email, credentials.password)
    auth.start_session(response, user.id)
    activity_log.log_activity(db, f"{user.email}: signed in", user_id=user.id)
    return user


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    response = Response(status_code=204)
    auth.end_session(request, response)
    return response


@router.get("/me", response_model=schemas.User)
def me(user: models.User = Depends(auth.current_user)):
    return user


@router.post("/password", status_code=204)
def change_password(change: schemas.PasswordChange, user: models.User = Depends(auth.current_user),
                    db: Session = Depends(database.get_db)) -> Response:
    """Change your own password; ends all your sessions and starts a fresh one."""
    if not auth.verify_password(user.password_hash, change.current_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    user.password_hash = auth.hash_password(change.new_password)
    db.commit()
    auth.revoke_sessions(user.id)
    response = Response(status_code=204)
    auth.start_session(response, user.id)
    return response
