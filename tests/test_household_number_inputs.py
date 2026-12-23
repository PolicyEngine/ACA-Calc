"""The calculator API gives the model numbers and refuses other text."""

import json

import numpy as np
import pytest

TestClient = pytest.importorskip(
    "fastapi.testclient",
    reason="API tests require FastAPI: run uv run --with fastapi pytest",
).TestClient

from aca_calc.calculations.household import build_household_situation
from src.aca_api import api

CALCULATE = {
    "age_head": 40,
    "age_spouse": 38,
    "dependent_ages": [10],
    "state": "TX",
    "county": "Travis County",
    "year": 2027,
    "show_ira": True,
    "show_700fpl": True,
    "show_additional_bracket": True,
    "show_simplified_bracket": True,
    "show_prior_year": True,
    "skip_cache": True,
}
AT_INCOME = {**CALCULATE, "income": 30_000}
EXPLAIN = {
    "age_head": 40,
    "state": "TX",
    "county": "Travis County",
    "is_expansion_state": False,
    "fpl": 15_960,
    "slcsp": 6_000,
    "fpl_400_income": 63_840,
    "fpl_700_income": 111_720,
    "medicaid_adult_threshold_pct": 0,
    "medicaid_child_threshold_pct": 201,
    "sample_income": 40_000,
    "ptc_baseline_at_sample": 2_000,
}
OTHER_TEXT = ["abc", "12 apples", "1,200", "nan", ""]
# Each route, its request, and how many simulations the request runs.
ROUTES = [
    ("calculate", CALCULATE, 6),
    ("calculate-stream", CALCULATE, 6),
    # Three scenarios, each with a second one for the premium without a credit.
    ("calculate-at-income", AT_INCOME, 6),
]
routes = pytest.mark.parametrize(("route", "request_body", "simulations"), ROUTES)


@pytest.fixture(autouse=True)
def given_to_the_model(monkeypatch):
    """The households the API builds simulations from."""
    received = []

    class Simulation:
        default_tax_benefit_system_instance = (
            api.Simulation.default_tax_benefit_system_instance
        )

        def __init__(self, situation, tax_benefit_system=None, reform=None):
            received.append(situation)
            self.people = situation["people"].values()
            self.tax_benefit_system = (
                tax_benefit_system or self.default_tax_benefit_system_instance
            )

        def calculate(self, variable, period, map_to=None):
            # The credit depends on the ages; the benchmark premium is zero.
            value = {
                "aca_ptc": sum(sum(person["age"].values()) for person in self.people),
                "aca_fpg": 10_000,
            }.get(variable, 0)
            return np.full(len(self.people), value)

    monkeypatch.setattr(api, "Simulation", Simulation)
    # H.R. 1834's system takes about 10 seconds to build.
    monkeypatch.setattr(
        api, "enhanced_system", lambda: Simulation.default_tax_benefit_system_instance
    )
    return received


@pytest.fixture
def client():
    return TestClient(api.app, raise_server_exceptions=False)


def answer(client, route, body):
    """Post a request and return its answer, the stream's from its last event."""
    response = client.post(f"/api/{route}", json=body)
    assert response.status_code == 200, response.text
    if route != "calculate-stream":
        return response.json()
    event = json.loads(response.text.strip().split("\n\n")[-1].removeprefix("data: "))
    assert event["step"] == "complete", event
    return event["result"]


def household(year, **options):
    return build_household_situation(
        40, 38, [10], "TX", county="Travis County", year=year, **options
    )


@pytest.mark.parametrize("route", ["calculate", "calculate-stream"])
def test_an_ordinary_request_is_unchanged(client, given_to_the_model, route):
    result = answer(client, route, CALCULATE)
    assert result["ptc_baseline"] == [88, 88, 88]
    current, prior = household(2027, with_axes=True), household(2026, with_axes=True)
    assert len(given_to_the_model) == 6
    assert given_to_the_model.count(current) == 5
    assert given_to_the_model.count(prior) == 1


def test_an_ordinary_request_at_one_income_is_unchanged(client, given_to_the_model):
    result = answer(client, "calculate-at-income", AT_INCOME)
    assert result["income"] == 30_000
    assert result["current"]["credit"] == 88

    def at_income(year, **changes):
        situation = household(year)
        situation["people"]["you"]["employment_income"] = {year: 30_000}
        for person in situation["people"].values():
            person.update(changes)
        return situation

    assert len(given_to_the_model) == 6
    for year, times in ((2027, 2), (2026, 1)):
        buying = at_income(year, pays_aca_premium={year: True})
        assert given_to_the_model.count(at_income(year)) == times
        assert given_to_the_model.count(buying) == times


@pytest.mark.parametrize(
    ("text", "number"), [("30000", 30_000), (" 12.5 ", 12.5), ("1e3", 1_000)]
)
def test_number_text_gives_the_same_answer_as_the_number(
    client, given_to_the_model, text, number
):
    def send(income):
        given_to_the_model.clear()
        result = answer(client, "calculate-at-income", {**AT_INCOME, "income": income})
        return result, sorted(given_to_the_model, key=repr)

    assert send(text) == send(number)


@routes
@pytest.mark.parametrize("text", OTHER_TEXT)
def test_other_text_is_refused_before_the_model(
    client, given_to_the_model, route, request_body, simulations, text
):
    changes = [{"age_head": text}, {"age_spouse": text}, {"dependent_ages": [text]}]
    changes += [{"dependent_ages": text}, {"year": text}]
    if "income" in request_body:
        changes.append({"income": text})
    for change in changes:
        response = client.post(f"/api/{route}", json={**request_body, **change})
        assert response.status_code == 422, change
        [error] = response.json()["detail"]
        assert error["loc"][:2] == ["body", *change]
    assert given_to_the_model == []


@pytest.mark.parametrize(
    ("route", "body", "field"),
    [("calculate-at-income", AT_INCOME, "income"), ("explain", EXPLAIN, "fpl")],
)
@pytest.mark.parametrize("value", ["nan", float("nan"), float("inf")])
def test_a_number_must_be_finite(client, given_to_the_model, route, body, field, value):
    # json.dumps writes NaN and Infinity, which the test client's own JSON can't.
    response = client.post(
        f"/api/{route}",
        content=json.dumps({**body, field: value}),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", field]
    assert error["msg"] == "Input should be a finite number"
    assert given_to_the_model == []


@pytest.fixture
def ages_as_text(monkeypatch):
    """Put a text in place of every age in the finished household."""

    def use(text):
        def build(*args, **kwargs):
            situation = build_household_situation(*args, **kwargs)
            for person in situation["people"].values():
                person["age"] = dict.fromkeys(person["age"], text)
            return situation

        monkeypatch.setattr(api, "build_household_situation", build)

    return use


@routes
def test_the_model_gets_the_finished_household_as_numbers(
    client, given_to_the_model, ages_as_text, route, request_body, simulations
):
    ages_as_text("1200")
    answer(client, route, request_body)
    assert len(given_to_the_model) == simulations
    for situation in given_to_the_model:
        ages = [age for p in situation["people"].values() for age in p["age"].values()]
        assert ages == [1200, 1200, 1200]


def test_the_premium_without_a_credit_uses_numbers(given_to_the_model):
    situation = household(2027)
    situation["people"]["you"]["employment_income"] = {2027: "30000"}
    system = api.Simulation.default_tax_benefit_system_instance
    api.premium_without_credit(situation, 2027, system, ["you"])
    [given] = given_to_the_model
    assert given["people"]["you"]["employment_income"] == {2027: 30_000}


@routes
@pytest.mark.parametrize("text", OTHER_TEXT)
def test_a_refused_household_is_explained(
    client, given_to_the_model, ages_as_text, route, request_body, simulations, text
):
    ages_as_text(text)
    body = {**request_body, "show_prior_year": False}
    response = client.post(f"/api/{route}", json=body)
    assert response.status_code == 400
    assert response.json() == {
        "detail": "Value at `people/you/age/2027` must be a number, but it is text."
    }
    assert given_to_the_model == []


@routes
def test_the_apis_own_errors_are_unchanged(
    client, monkeypatch, route, request_body, simulations
):
    response = client.post(f"/api/{route}", json={**request_body, "age_head": 12})
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["msg"] == "Input should be greater than or equal to 18"
    assert error["input"] == 12

    def fail(*args, **kwargs):
        raise RuntimeError("no answer")

    monkeypatch.setattr(api, "credit_at_400_percent", fail)
    response = client.post(f"/api/{route}", json=request_body)
    if route == "calculate-stream":
        last = response.text.strip().split("\n\n")[-1].removeprefix("data: ")
        assert json.loads(last) == {"step": "error", "error": "Calculation error: no answer"}
    else:
        assert response.status_code == 500
        assert response.json() == {"detail": "Calculation error: no answer"}
