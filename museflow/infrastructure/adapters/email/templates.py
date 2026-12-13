from dataclasses import dataclass
from typing import Final

from museflow.domain.enums import Locale


@dataclass(frozen=True, kw_only=True)
class EmailTemplate:
    subject: str
    body: str  # `{link}` where the message carries one


REGISTRATION_LINK: Final[dict[Locale, EmailTemplate]] = {
    Locale.EN: EmailTemplate(
        subject="Confirm your email to create your MuseFlow account",
        body=(
            "Hello,\n\n"
            "Open this link to create your MuseFlow account and choose its password:\n\n"
            "{link}\n\n"
            "The link works only once, and expires soon. If you did not ask for an account, ignore this email: none is\n"
            "created.\n"
        ),
    ),
    Locale.FR: EmailTemplate(
        subject="Confirmez votre email pour créer votre compte MuseFlow",
        body=(
            "Bonjour,\n\n"
            "Ouvrez ce lien pour créer votre compte MuseFlow et choisir son mot de passe :\n\n"
            "{link}\n\n"
            "Le lien ne sert qu'une fois, et expire bientôt. Si vous n'avez pas demandé de compte, ignorez cet email :\n"
            "aucun n'est créé.\n"
        ),
    ),
    Locale.ES: EmailTemplate(
        subject="Confirma tu correo para crear tu cuenta de MuseFlow",
        body=(
            "Hola:\n\n"
            "Abre este enlace para crear tu cuenta de MuseFlow y elegir su contraseña:\n\n"
            "{link}\n\n"
            "El enlace funciona una sola vez y caduca pronto. Si no pediste una cuenta, ignora este correo: no se\n"
            "crea ninguna.\n"
        ),
    ),
}

REGISTRATION_NOTICE: Final[dict[Locale, EmailTemplate]] = {
    Locale.EN: EmailTemplate(
        subject="Someone tried to register with your email on MuseFlow",
        body=(
            "Hello,\n\n"
            "Someone tried to create a MuseFlow account with your email, which already has one. If it was you, log "
            "in with your password instead.\n\n"
            "If it was not you, ignore this email: your account has not changed.\n"
        ),
    ),
    Locale.FR: EmailTemplate(
        subject="Quelqu'un a tenté de s'inscrire avec votre email sur MuseFlow",
        body=(
            "Bonjour,\n\n"
            "Quelqu'un a tenté de créer un compte MuseFlow avec votre email, qui en a déjà un. Si c'était vous, "
            "connectez-vous plutôt avec votre mot de passe.\n\n"
            "Si ce n'était pas vous, ignorez cet email : votre compte n'a pas changé.\n"
        ),
    ),
    Locale.ES: EmailTemplate(
        subject="Alguien intentó registrarse con tu correo en MuseFlow",
        body=(
            "Hola:\n\n"
            "Alguien intentó crear una cuenta de MuseFlow con tu correo, que ya tiene una. Si fuiste tú, inicia "
            "sesión con tu contraseña.\n\n"
            "Si no fuiste tú, ignora este correo: tu cuenta no ha cambiado.\n"
        ),
    ),
}

PASSWORD_RESET_LINK: Final[dict[Locale, EmailTemplate]] = {
    Locale.EN: EmailTemplate(
        subject="Reset your MuseFlow password",
        body=(
            "Hello,\n\n"
            "Open this link to choose a new password for your MuseFlow account:\n\n"
            "{link}\n\n"
            "The link works only once, and expires within the hour. If you did not ask for it, ignore this email: your\n"
            "password has not changed.\n"
        ),
    ),
    Locale.FR: EmailTemplate(
        subject="Réinitialisez votre mot de passe MuseFlow",
        body=(
            "Bonjour,\n\n"
            "Ouvrez ce lien pour choisir un nouveau mot de passe pour votre compte MuseFlow :\n\n"
            "{link}\n\n"
            "Le lien ne sert qu'une fois, et expire dans l'heure. Si vous ne l'avez pas demandé, ignorez cet email :\n"
            "votre mot de passe n'a pas changé.\n"
        ),
    ),
    Locale.ES: EmailTemplate(
        subject="Restablece tu contraseña de MuseFlow",
        body=(
            "Hola:\n\n"
            "Abre este enlace para elegir una nueva contraseña para tu cuenta de MuseFlow:\n\n"
            "{link}\n\n"
            "El enlace funciona una sola vez y caduca en una hora. Si no lo pediste, ignora este correo: tu\n"
            "contraseña no ha cambiado.\n"
        ),
    ),
}

PASSWORD_CHANGE_NOTICE: Final[dict[Locale, EmailTemplate]] = {
    Locale.EN: EmailTemplate(
        subject="Your MuseFlow password changed",
        body=(
            "Hello,\n\n"
            "The password of your MuseFlow account just changed, and every other device was logged out.\n\n"
            "If it was not you, reset your password at once from the login page, then check the email of your\n"
            "account.\n"
        ),
    ),
    Locale.FR: EmailTemplate(
        subject="Votre mot de passe MuseFlow a changé",
        body=(
            "Bonjour,\n\n"
            "Le mot de passe de votre compte MuseFlow vient de changer, et tous vos autres appareils ont été "
            "déconnectés.\n\n"
            "Si ce n'était pas vous, réinitialisez tout de suite votre mot de passe depuis la page de connexion, puis\n"
            "vérifiez l'email de votre compte.\n"
        ),
    ),
    Locale.ES: EmailTemplate(
        subject="Tu contraseña de MuseFlow cambió",
        body=(
            "Hola:\n\n"
            "La contraseña de tu cuenta de MuseFlow acaba de cambiar, y se cerró la sesión en todos tus otros "
            "dispositivos.\n\n"
            "Si no fuiste tú, restablece tu contraseña de inmediato desde la página de inicio de sesión y luego\n"
            "revisa el correo de tu cuenta.\n"
        ),
    ),
}

EMAIL_CHANGE_LINK: Final[dict[Locale, EmailTemplate]] = {
    Locale.EN: EmailTemplate(
        subject="Confirm the new email of your MuseFlow account",
        body=(
            "Hello,\n\n"
            "Open this link to make this address the email of your MuseFlow account:\n\n"
            "{link}\n\n"
            "The link works only once, and expires soon. If you did not ask for it, ignore this email: no account\n"
            "changes.\n"
        ),
    ),
    Locale.FR: EmailTemplate(
        subject="Confirmez le nouvel email de votre compte MuseFlow",
        body=(
            "Bonjour,\n\n"
            "Ouvrez ce lien pour faire de cette adresse l'email de votre compte MuseFlow :\n\n"
            "{link}\n\n"
            "Le lien ne sert qu'une fois, et expire bientôt. Si vous ne l'avez pas demandé, ignorez cet email : aucun\n"
            "compte ne change.\n"
        ),
    ),
    Locale.ES: EmailTemplate(
        subject="Confirma el nuevo correo de tu cuenta de MuseFlow",
        body=(
            "Hola:\n\n"
            "Abre este enlace para que esta dirección sea el correo de tu cuenta de MuseFlow:\n\n"
            "{link}\n\n"
            "El enlace funciona una sola vez y caduca pronto. Si no lo pediste, ignora este correo: ninguna cuenta\n"
            "cambia.\n"
        ),
    ),
}

EMAIL_CHANGE_ATTEMPT_NOTICE: Final[dict[Locale, EmailTemplate]] = {
    Locale.EN: EmailTemplate(
        subject="Someone tried to use your email on a MuseFlow account",
        body=(
            "Hello,\n\n"
            "Someone tried to change the email of a MuseFlow account to yours, which already has one.\n\n"
            "Ignore this email: your account has not changed.\n"
        ),
    ),
    Locale.FR: EmailTemplate(
        subject="Quelqu'un a tenté d'utiliser votre email sur un compte MuseFlow",
        body=(
            "Bonjour,\n\n"
            "Quelqu'un a tenté de remplacer l'email d'un compte MuseFlow par le vôtre, qui en a déjà un.\n\n"
            "Ignorez cet email : votre compte n'a pas changé.\n"
        ),
    ),
    Locale.ES: EmailTemplate(
        subject="Alguien intentó usar tu correo en una cuenta de MuseFlow",
        body=(
            "Hola:\n\n"
            "Alguien intentó cambiar el correo de una cuenta de MuseFlow por el tuyo, que ya tiene una.\n\n"
            "Ignora este correo: tu cuenta no ha cambiado.\n"
        ),
    ),
}

EMAIL_CHANGE_NOTICE: Final[dict[Locale, EmailTemplate]] = {
    Locale.EN: EmailTemplate(
        subject="The email of your MuseFlow account changed",
        body=(
            "Hello,\n\n"
            "Your MuseFlow account no longer uses this address: its email just changed.\n\n"
            "If it was not you, someone knows your password: ask the administrator of your MuseFlow to restore your\n"
            "email.\n"
        ),
    ),
    Locale.FR: EmailTemplate(
        subject="L'email de votre compte MuseFlow a changé",
        body=(
            "Bonjour,\n\n"
            "Votre compte MuseFlow n'utilise plus cette adresse : son email vient de changer.\n\n"
            "Si ce n'était pas vous, quelqu'un connaît votre mot de passe : demandez à l'administrateur de votre\n"
            "MuseFlow de rétablir votre email.\n"
        ),
    ),
    Locale.ES: EmailTemplate(
        subject="El correo de tu cuenta de MuseFlow cambió",
        body=(
            "Hola:\n\n"
            "Tu cuenta de MuseFlow ya no usa esta dirección: su correo acaba de cambiar.\n\n"
            "Si no fuiste tú, alguien conoce tu contraseña: pide al administrador de tu MuseFlow que restablezca\n"
            "tu correo.\n"
        ),
    ),
}
