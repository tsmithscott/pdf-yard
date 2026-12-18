from pathlib import Path

import pikepdf
from fastapi import HTTPException

from .common import open_pdf


def protect(
    src: Path,
    label: str,
    out: Path,
    password: str,
    owner_password: str = "",
    allow_print: bool = True,
    allow_copy: bool = True,
    allow_modify: bool = True,
) -> None:
    """Encrypt with AES-256. Anyone opening the file needs `password`.
    Restrictions only bind readers who don't know the owner password, so
    they are only meaningful when a different owner password is set."""
    if not password:
        raise HTTPException(400, "Enter a password")
    if len(password) > 127 or len(owner_password) > 127:
        raise HTTPException(400, "Passwords can be at most 127 characters")
    permissions = pikepdf.Permissions(
        print_lowres=allow_print,
        print_highres=allow_print,
        extract=allow_copy,
        accessibility=True,
        modify_annotation=allow_modify,
        modify_assembly=allow_modify,
        modify_form=allow_modify,
        modify_other=allow_modify,
    )
    with open_pdf(src, label) as pdf:
        pdf.save(
            out,
            encryption=pikepdf.Encryption(
                user=password, owner=owner_password or password, R=6, allow=permissions
            ),
        )


def unlock(src: Path, label: str, out: Path, password: str) -> None:
    """Remove the password and any restrictions, given the correct password.
    Files with only an owner password (restrictions, no open password) can be
    unlocked without one, so a wrong password is ignored for those."""
    try:
        with pikepdf.open(src):
            needs_password = False
    except pikepdf.PasswordError:
        needs_password = True
    except pikepdf.PdfError:
        needs_password = False  # damaged; open_pdf below explains
    if needs_password and not password:
        raise HTTPException(400, f"Enter the password that opens {label}")
    with open_pdf(src, label, password if needs_password else "") as pdf:
        if not pdf.is_encrypted:
            raise HTTPException(400, f"{label} is not password protected")
        pdf.save(out)  # saving without `encryption` writes an unencrypted file
