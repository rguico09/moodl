"""Data shown to the user."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel


class Course(BaseModel):
    id: int
    code: str
    name: str
    url: str


class Item(BaseModel):
    number: int  # Position in the course, as shown by `moodl show`.
    id: int
    name: str
    kind: str
    url: str | None
    available: bool
    # Whether Moodle is waiting to mark this as done.
    incomplete: bool


class Section(BaseModel):
    path: list[str]  # Section title, preceded by its parent's for a subsection.
    items: list[Item]


class Deadline(BaseModel):
    id: int
    title: str
    course: str
    when: AwareDatetime
    # "unlisted": on the calendar, but not on Moodle's list of outstanding work.
    state: Literal["to do", "overdue", "opens", "unlisted"]
    url: str


class Grade(BaseModel):
    name: str
    grade: str | None  # As Moodle displays it: a number, a letter or words. None if not graded.
    range: str
    percentage: str | None
    weight: str | None
    feedback: str
    is_total: bool
    url: str | None


class GradeReport(BaseModel):
    course: str
    available: bool  # False if no grade report was found.
    grades: list[Grade]


class NewsItem(BaseModel):
    id: int
    kind: Literal["announcement", "notification"]
    title: str
    course: str
    author: str
    when: AwareDatetime
    url: str


class Post(BaseModel):
    title: str
    author: str
    when: AwareDatetime
    text: str
    attachments: list[str]
    url: str
