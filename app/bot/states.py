"""États FSM (aiogram) pour les saisies en plusieurs étapes du panneau admin."""
from aiogram.fsm.state import State, StatesGroup


class AddApi(StatesGroup):
    name = State()
    kind = State()
    url = State()
    key = State()


class AddChannel(StatesGroup):
    chat = State()


class SetHours(StatesGroup):
    hours = State()


class EditPublication(StatesGroup):
    caption = State()


class GrantAccess(StatesGroup):
    telegram_id = State()


class AddAdmin(StatesGroup):
    telegram_id = State()


class ImportAnime(StatesGroup):
    query = State()
    pick = State()


class ManualAnime(StatesGroup):
    title = State()
    synopsis = State()
    cover = State()
    date = State()
    genres = State()
    watch = State()


class PublishEpisode(StatesGroup):
    number = State()


# --- Espace « Mes chaînes » (utilisateurs) ---
class UserAddChannel(StatesGroup):
    chat = State()


class SetTag(StatesGroup):
    tag = State()


class SetTemplate(StatesGroup):
    template = State()


class SetThumbnail(StatesGroup):
    photo = State()


class SendFile(StatesGroup):
    file = State()
    title = State()
    season = State()
    episode = State()
    lang = State()
    confirm = State()
