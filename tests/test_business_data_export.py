import os
from datetime import datetime, timedelta
from pathlib import Path
from stat import S_IMODE
from zipfile import ZipFile

import pytest

from app.models.models import Booking, Master, Salon, Service, User
from app.models.sport import SportBooking, SportOrganization, SportService
from app.scripts.export_business_data import export_archive


async def test_export_is_scoped_masks_formulas_and_omits_visitor_identifiers(db_session, tmp_path: Path):
    now = datetime.now()
    async with db_session() as db:
        visitor = User(phone="+79995551071", full_name="Скрытый посетитель", hashed_password="test")
        staff = User(phone="+79995551072", full_name="Тестовый мастер", hashed_password="test")
        other_staff = User(phone="+79995551074", full_name="Другой тестовый мастер", hashed_password="test")
        salon = Salon(name="Наш салон", address="Томск", latitude=1, longitude=1, phone="+79995551070")
        other = Salon(name="Соседний салон", address="Томск", latitude=1, longitude=1, phone="+79995551073")
        club = SportOrganization(slug="export-test", name="Наш клуб", city="Томск")
        other_club = SportOrganization(slug="export-test-other", name="Другой клуб", city="Томск")
        db.add_all([visitor, staff, other_staff, salon, other, club, other_club])
        await db.flush()
        master = Master(user_id=staff.id, salon_id=salon.id, specialization="Мастер")
        other_master = Master(user_id=other_staff.id, salon_id=other.id, specialization="Мастер")
        db.add_all([master, other_master])
        await db.flush()
        service = Service(master_id=master.id, name="=Формула()", price=100, duration_minutes=30)
        db.add_all([service, Service(master_id=other_master.id, name="Чужая услуга", price=100, duration_minutes=30),
                    SportService(organization_id=club.id, name="Занятие", price=100),
                    SportService(organization_id=other_club.id, name="Чужое занятие", price=100)])
        await db.flush()
        db.add_all([
            Booking(client_id=visitor.id, master_id=master.id, service_id=service.id, start_time=now,
                    end_time=now + timedelta(minutes=30),
                    guest_email="visitor@example.com", guest_manage_token="fixture-private-token"),
            SportBooking(organization_id=club.id, client_id=visitor.id, contact_name="Скрытый посетитель",
                         participant="self", contact_email="visitor@example.com", kind="group", requested_gym="Зал",
                         requested_discipline="Вид спорта"),
        ])
        await db.commit()
        for direction, cabinet_id, foreign_service in (
            ("beauty", salon.id, "Чужая услуга"), ("sport", club.id, "Чужое занятие"),
        ):
            path = tmp_path / f"{direction}.zip"
            args = dict(direction=direction, cabinet_id=cabinet_id, request_reference="тест-выгрузка", destination=path)
            counts = await export_archive(db, **args)
            assert counts["services"] == counts["bookings"] == 1
            if os.name == "posix":
                assert S_IMODE(path.stat().st_mode) == 0o600
            with ZipFile(path) as archive:
                csv = "\n".join(archive.read(name).decode("utf-8-sig") for name in archive.namelist())
            assert foreign_service not in csv and "Скрытый посетитель" not in csv and "client_id" not in csv
            assert "visitor@example.com" not in csv and "fixture-private-token" not in csv
            if direction == "beauty":
                assert "'=Формула()" in csv
            with pytest.raises(FileExistsError):
                await export_archive(db, **args)
