"""Data shown to the user."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel


class Course(BaseModel):
    id: int
    code: str
    name: str
    url: str


class Deadline(BaseModel):
    id: int
    title: str
    course: str
    when: AwareDatetime
    # "unlisted": on the calendar, but not on Moodle's list of outstanding work.
    state: Literal["to do", "overdue", "opens", "unlisted"]
    url: str
