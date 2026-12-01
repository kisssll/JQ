"""Выгрузка услуг, расписания и записей по проверенному запросу лицензиата."""

import argparse
import asyncio
import csv
import io
import os
from datetime import date, datetime, time
from enum import Enum
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from sqlalchemy import select, text

from app.db.session import AsyncSessionLocal
from app.models.models import Booking, Master, Salon, Schedule, Service
from app.models.sport import (
    SportBooking, SportCoach, SportCoachSchedule, SportOrganization, SportService, SportTraining, SportTrainingException,
)


def _beauty_queries(salon_id):
    return {
        "services": select(Service.id, Service.name, Service.price, Service.duration_minutes, Service.is_active)
        .join(Master, Master.id == Service.master_id).where(Master.salon_id == salon_id).order_by(Service.id),
        "schedule": select(Schedule.master_id, Schedule.day_of_week, Schedule.start_time, Schedule.end_time)
        .join(Master, Master.id == Schedule.master_id).where(Master.salon_id == salon_id)
        .order_by(Schedule.master_id, Schedule.day_of_week, Schedule.start_time),
        "bookings": select(Booking.master_id, Booking.service_id, Booking.start_time, Booking.end_time, Booking.status,
                           Booking.final_price).join(Master, Master.id == Booking.master_id)
        .where(Master.salon_id == salon_id).order_by(Booking.start_time, Booking.id),
    }


def _sport_queries(organization_id):
    return {
        "services": select(SportService.id, SportService.name, SportService.price, SportService.duration_minutes,
                           SportService.is_active).where(SportService.organization_id == organization_id)
        .order_by(SportService.id),
        "schedule": select(SportTraining.code, SportTraining.weekdays, SportTraining.start_time, SportTraining.end_time,
                           SportTraining.discipline, SportTraining.is_active)
        .where(SportTraining.organization_id == organization_id).order_by(SportTraining.id),
        "schedule_exceptions": select(SportTraining.code, SportTrainingException.class_date, SportTrainingException.is_cancelled)
        .join(SportTraining, SportTraining.id == SportTrainingException.training_id)
        .where(SportTraining.organization_id == organization_id).order_by(SportTrainingException.class_date),
        "coach_schedule": select(SportCoachSchedule.coach_id, SportCoachSchedule.day_of_week,
                                 SportCoachSchedule.window_date, SportCoachSchedule.service_id, SportCoachSchedule.venue_id,
                                 SportCoachSchedule.start_time, SportCoachSchedule.end_time, SportCoachSchedule.is_active)
        .join(SportCoach, SportCoach.id == SportCoachSchedule.coach_id)
        .where(SportCoach.organization_id == organization_id)
        .order_by(SportCoachSchedule.coach_id, SportCoachSchedule.window_date, SportCoachSchedule.day_of_week,
                  SportCoachSchedule.start_time),
        "bookings": select(SportBooking.coach_id, SportBooking.service_id, SportBooking.requested_date,
                           SportBooking.start_time, SportBooking.end_time, SportBooking.status)
        .where(SportBooking.organization_id == organization_id).order_by(SportBooking.requested_date, SportBooking.id),
    }


def _cell(value):
    if isinstance(value, Enum):
        value = value.value
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, list):
        return ",".join(map(str, value))
    if isinstance(value, str) and value.lstrip("\ufeff \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


async def export_archive(db, *, direction, cabinet_id, request_reference, destination):
    if not request_reference.strip():
        raise ValueError("Укажите номер подтверждённого запроса.")
    if direction == "beauty":
        cabinet, queries = Salon, _beauty_queries(cabinet_id)
    elif direction == "sport":
        cabinet, queries = SportOrganization, _sport_queries(cabinet_id)
    else:
        raise ValueError("Выберите бьюти или спорт.")
    if await db.scalar(select(cabinet.id).where(cabinet.id == cabinet_id)) is None:
        raise ValueError("Кабинет не найден.")
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError("Путь к архиву уже занят.")
    # Архив появляется по указанному пути только после завершения всех выборок.
    counts = []
    with NamedTemporaryFile(dir=destination.parent) as handle:
        with ZipFile(handle, "w", compression=ZIP_DEFLATED) as archive:
            for name, query in queries.items():
                result = await db.stream(query)
                count = 0
                with archive.open(f"{name}.csv", "w") as member:
                    with io.TextIOWrapper(member, encoding="utf-8-sig", newline="") as csv_file:
                        writer = csv.writer(csv_file)
                        writer.writerow(result.keys())
                        async for row in result:
                            writer.writerow([_cell(value) for value in row])
                            count += 1
                counts.append((name, count))
            meta = io.StringIO(newline="")
            writer = csv.writer(meta)
            writer.writerow(("direction", "cabinet_id", "request", "section", "row_count"))
            for name, count in counts:
                writer.writerow((direction, cabinet_id, _cell(request_reference), name, count))
            archive.writestr("export.csv", meta.getvalue().encode("utf-8-sig"))
        handle.flush()
        os.link(handle.name, destination)
    return dict(counts)


async def _run(args):
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        await export_archive(db, direction=args.direction, cabinet_id=args.cabinet_id,
                             request_reference=args.request, destination=args.output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("direction", choices=("beauty", "sport"))
    parser.add_argument("cabinet_id", type=int)
    parser.add_argument("--request", required=True, help="Номер проверенного обращения")
    parser.add_argument("--output", type=Path, required=True, help="Путь к новому ZIP в закрытом каталоге")
    try:
        asyncio.run(_run(parser.parse_args()))
    except (ValueError, FileExistsError) as exc:
        parser.exit(1, f"Выгрузка: {exc}\n")
