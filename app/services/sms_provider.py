# app/services/sms_provider.py
"""Отправка кода подтверждения: SMSC.ru (SMS и голосовой код), резерв —
SMS.ru (только SMS). SMS_MODE=mock — код никуда не уходит, виден в логе и
в dev_code ответа /send-code (для разработки и до подключения провайдера).
"""
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


def _mask_phone(phone: str) -> str:
    # Живые логи не должны быть вторым хранилищем номеров (152-ФЗ)
    return phone[:-4] + "**" + phone[-2:] if len(phone) > 6 else phone


class BaseSMSProvider:
    async def send(self, phone: str, code: str, method: str) -> str | None:
        raise NotImplementedError


class MockProvider(BaseSMSProvider):
    async def send(self, phone: str, code: str, method: str) -> str | None:
        logger.info("MOCK %s -> %s CODE=%s", method.upper(), phone, code)
        return code


class SMSCProvider(BaseSMSProvider):
    """SMSC.ru — SMS и звонок, в котором провайдер озвучивает свой код."""

    async def send(self, phone: str, code: str, method: str) -> str | None:
        phone_clean = phone.lstrip("+")
        url = "https://smsc.ru/sys/send.php"

        if method == "flash_call":
            params = {
                "login": settings.SMSC_LOGIN,
                "psw": settings.SMSC_PASSWORD,
                "phones": phone_clean,
                "mes": "code",
                "call": 1,
                "fmt": 3,
            }
        else:
            params = {
                "login": settings.SMSC_LOGIN,
                "psw": settings.SMSC_PASSWORD,
                "phones": phone_clean,
                "mes": f"Код подтверждения: {code}",
                "sender": settings.SMSC_SENDER_ID,
                "fmt": 3,
            }

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(url, data=params)
                response.raise_for_status()
                data = response.json()
                if "error" in data:
                    logger.error("SMSC error code: %s", data.get("error_code"))
                    return None
                if method == "flash_call":
                    voice_code = str(data.get("code", ""))
                    if len(voice_code) != 4 or not voice_code.isascii() or not voice_code.isdigit():
                        logger.error("SMSC did not return a valid voice code")
                        return None
                    return voice_code
                logger.info("SMSC: %s отправлен на %s", method, _mask_phone(phone))
                return code
        except Exception:
            logger.exception("SMSC request failed")
            return None


class SMSRuProvider(BaseSMSProvider):
    """SMS.ru — резервный канал (только SMS, без flash-call)."""

    async def send(self, phone: str, code: str, method: str) -> str | None:
        phone_clean = phone.lstrip("+")
        url = "https://sms.ru/sms/send"
        params = {
            "api_id": settings.SMSRU_API_ID,
            "to": phone_clean,
            "msg": f"Код подтверждения: {code}",
            "json": 1,
        }

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.get(url, params=params)
                data = response.json()
                if data.get("status") != "OK":
                    logger.error("SMS.ru error: %s", data)
                    return None
                logger.info("SMS.ru: SMS отправлен на %s", _mask_phone(phone))
                return code
        except Exception:
            logger.exception("SMS.ru request failed")
            return None


async def send_otp_code(phone: str, code: str, method: str) -> str | None:
    """Возвращает фактически доставляемый код или None при ошибке."""
    if settings.SMS_MODE == "mock":
        return await MockProvider().send(phone, code, method)

    sent_code = await SMSCProvider().send(phone, code, method)
    if sent_code is not None:
        return sent_code

    if method == "sms":
        logger.warning("SMSC недоступен, пробуем SMS.ru")
        return await SMSRuProvider().send(phone, code, method)

    return None
