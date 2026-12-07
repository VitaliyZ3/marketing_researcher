from datetime import timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session

from app.db import get_session
from app.models import User
from app.pipeline.base import PIPELINE_ORDER, STEP_TITLES
from app.routes import current_user, optional_user, templates
from app.routes.projects import user_projects
from app.services import auth

router = APIRouter()

LOGIN_ERROR = "Неправильна пошта або пароль"
EMAIL_TAKEN = "Акаунт з такою поштою вже існує. Увійдіть"


def safe_next(next_url: str | None) -> str:
    """Лише відносний шлях усередині застосунку — без відкритого редиректу на інший сайт."""
    if next_url and next_url.startswith("/") and not next_url.startswith(("//", "/\\")):
        return next_url
    return "/"


def _login_response(session: Session, user: User, target: str) -> RedirectResponse:
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        auth.SESSION_COOKIE, auth.create_session(session, user.id),
        max_age=int(timedelta(days=auth.SESSION_TTL_DAYS).total_seconds()),
        httponly=True, samesite="lax", path="/",
    )
    return response


@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request, user: User | None = Depends(optional_user)):
    if user is not None:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "register.html", {"errors": [], "email": ""})


@router.post("/register", response_class=HTMLResponse)
def register(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    session: Session = Depends(get_session),
):
    errors = auth.validate_registration(email, password)
    if not errors and auth.get_user_by_email(session, email):
        errors = [EMAIL_TAKEN]
    if errors:
        return templates.TemplateResponse(
            request, "register.html", {"errors": errors, "email": email.strip()}, status_code=422
        )
    user = auth.create_user(session, email, password)
    return _login_response(session, user, "/welcome")


@router.get("/welcome", response_class=HTMLResponse)
def welcome_page(request: Request, user: User = Depends(current_user)):
    """Мінімальний онбординг: показується одразу після реєстрації, доступний і з профілю."""
    return templates.TemplateResponse(
        request, "welcome.html",{"user": user, "steps": [(STEP_TITLES[s], s) for s in PIPELINE_ORDER]}
    )


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/", user: User | None = Depends(optional_user)):
    if user is not None:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": None, "email": "", "next": safe_next(next)})


@router.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    next: str = Form("/"),
    session: Session = Depends(get_session),
):
    user = auth.authenticate(session, email, password)
    if user is None:
        return templates.TemplateResponse(
            request, "login.html", {"error": LOGIN_ERROR, "email": email.strip(), "next": safe_next(next)},
            status_code=401,
        )
    return _login_response(session, user, safe_next(next))


@router.post("/logout")
def logout(request: Request, session: Session = Depends(get_session)):
    token = request.cookies.get(auth.SESSION_COOKIE)
    if token:
        auth.delete_session(session, token)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return response


@router.get("/profile", response_class=HTMLResponse)
def profile_page(
    request: Request, saved: bool = False,
    session: Session = Depends(get_session), user: User = Depends(current_user),
):
    return templates.TemplateResponse(
        request, "profile.html", {"user": user, "items": user_projects(session, user), "saved": saved}
    )


@router.post("/profile")
def save_profile(name: str = Form(""), session: Session = Depends(get_session), user: User = Depends(current_user)):
    user.name = name.strip()
    session.add(user)
    session.commit()
    return RedirectResponse("/profile?saved=1", status_code=303)
