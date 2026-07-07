from typing import Any

from pydantic import BaseModel, Field


class BindRequest(BaseModel):
    openid: str = Field(min_length=1)
    student_id: str = Field(min_length=1)
    password: str = Field(min_length=1)


class BindResponse(BaseModel):
    success: bool
    message: str


class GradeItem(BaseModel):
    course_name: str
    term: str = ""
    score: str = ""
    credit: str = ""
    grade_point: str = ""
    student_name: str = ""
    average_score: str = ""
    overall_grade_point: str = ""
    raw: dict[str, Any] = Field(default_factory=dict)


class ScheduleItem(BaseModel):
    course_name: str
    weekday: str = ""
    day_label: str = ""
    section: str = ""
    teacher: str = ""
    location: str = ""
    weeks: str = ""
    raw: dict[str, Any] = Field(default_factory=dict)
