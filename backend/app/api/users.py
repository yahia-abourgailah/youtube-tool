from typing import List

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import auth, database, models, schemas
from ..roles import Role

router = APIRouter(dependencies=[Depends(auth.require_role(Role.ADMIN))])


@router.get("/", response_model=List[schemas.User])
def list_users(db: Session = Depends(database.get_db)):
    return db.query(models.User).order_by(models.User.email).all()


@router.post("/", response_model=schemas.User, status_code=201)
def create_user(new_user: schemas.UserCreate, db: Session = Depends(database.get_db)):
    user = models.User(
        email=new_user.email,
        password_hash=auth.hash_password(new_user.password),
        role=new_user.role.value,
        is_active=True,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A user with this email already exists")
    db.refresh(user)
    return user


@router.patch("/{user_id}", response_model=schemas.User)
def update_user(user_id: int, changes: schemas.UserUpdate, response: Response,
                db: Session = Depends(database.get_db), me: models.User = Depends(auth.current_user)):
    """Change a user's role, active flag or password. The last active admin cannot be demoted or deactivated.

    Resetting your own password here keeps you signed in with a fresh session.
    """
    admin_ids = auth.lock_active_admins(db)
    user = db.get(models.User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    loses_admin = user.id in admin_ids and (
        (changes.role is not None and changes.role != Role.ADMIN) or changes.is_active is False
    )
    if loses_admin and len(admin_ids) == 1:
        raise HTTPException(status_code=409, detail="Cannot remove the last active admin")

    if changes.role is not None:
        user.role = changes.role.value
    if changes.is_active is not None:
        user.is_active = changes.is_active
    if changes.password is not None:
        user.password_hash = auth.hash_password(changes.password)
    db.commit()

    if changes.is_active is False or changes.password is not None:
        auth.revoke_sessions(user.id)
        if user.id == me.id and user.is_active:
            auth.start_session(response, user.id)
    return user
