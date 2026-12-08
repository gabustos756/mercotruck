from fastapi.templating import Jinja2Templates
from app.core.config import settings
from app.domain.services.merchandise_service import get_category_visual

templates = Jinja2Templates(directory="app/templates")

# Register global Jinja variables accessible in all HTML templates
templates.env.globals["google_maps_api_key"] = settings.GOOGLE_MAPS_API_KEY
templates.env.globals["cat_visual"] = get_category_visual
