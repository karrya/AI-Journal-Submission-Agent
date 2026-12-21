from types import SimpleNamespace

import pytest

from app.automation.registration_contracts import RegistrationData
from app.automation.registration_fields import (
    field_key_for_control,
    field_key_for_text,
    local_field_values,
)


def control(label, *, input_type="text", autocomplete=None, role="input", options=()):
    return SimpleNamespace(
        label=label,
        input_type=input_type,
        autocomplete=autocomplete,
        role=role,
        options=tuple(options),
    )


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("USER_FIRSTNAME", "given_name"),
        ("USER_LASTNAME", "family_name"),
        ("USER_EMAIL1", "login_name"),
        ("USER_EMAIL_CONFIRM1", "login_name"),
        ("USER_EMAIL2", None),
        ("CC_EMAIL1", None),
        ("PASSWORD", "secret"),
        ("USER_SALUTATION", "salutation"),
        ("ADDRESS_11", "address_line1"),
        ("ADDRESS_21", "address_line2"),
        ("ADDRESS_31", None),
        ("ADDRESS_12", None),
        ("CITY1", "city"),
        ("CITY2", None),
        ("STATE1", "region"),
        ("STATE2", None),
        ("ZIP1", "postal_code"),
        ("COUNTRY1", "country_code"),
        ("COUNTRY2", None),
        ("PHONE_1", "phone_number"),
        ("FAX1", None),
        ("INSTITUTION_NAME1", "institution_name"),
        ("DEPARTMENT_NAME1", "department"),
    ],
)
def test_classifies_scholarone_numeric_control_names(label, expected):
    assert field_key_for_text(label) == expected


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Address Line 1", "address_line1"),
        ("ADDRESS LINE 2", "address_line2"),
        ("地址第一行", "address_line1"),
        ("地址第二行", "address_line2"),
        ("Street Address", "address_line1"),
        ("City", "city"),
        ("城市", "city"),
        ("State/Province:", "region"),
        ("省/州", "region"),
        ("Postal Code", "postal_code"),
        ("ZIP", "postal_code"),
        ("邮编", "postal_code"),
        ("Country/Region", "country_code"),
        ("Country", "country_code"),
        ("国家", "country_code"),
        ("E-mail", "login_name"),
        ("Email address", "login_name"),
        ("Confirm Email", "login_name"),
        ("邮箱", "login_name"),
        ("Phone", "phone_number"),
        ("Phone country code", "phone_country_code"),
        ("Department", "department"),
        ("院系", "department"),
        ("Institution", "institution_name"),
        ("Position", "position_title"),
        ("ORCID", "orcid"),
        ("Given name", "given_name"),
        ("Family name", "family_name"),
        ("Middle name", "middle_name"),
        ("Title *", "salutation"),
        ("Degree", "degree"),
        ("Position", "position_title"),
        ("Professional Title", "position_title"),
        ("Re-type Password *", "confirm_secret"),
        ("Enter preferred user name *", "login_name"),
        ("Street Address", "address_line1"),
        ("State or Province", "region"),
        ("Zip or Postal Code", "postal_code"),
        ("Country or Region *", "country_code"),
    ],
)
def test_classifies_generic_field_labels(label, expected):
    assert field_key_for_text(label) == expected


def test_classification_uses_input_type_and_autocomplete():
    assert field_key_for_text("", input_type="email") == "login_name"
    assert field_key_for_text("Identificador", autocomplete="username") == "login_name"
    assert field_key_for_text("Clave", input_type="password") == "secret"
    assert field_key_for_control(control("", input_type="email")) == "login_name"
    assert field_key_for_control(control("First", autocomplete="given-name")) == "given_name"


def test_local_field_values_covers_address_email_and_contact_fields():
    data = RegistrationData(
        task_id="task-fields",
        login_name="synthetic-login",
        secret="classified-secret",
        profile={
            "given_name": "Fang",
            "middle_name": "Ai",
            "family_name": "Han",
            "display_name": "Han Ai Fang",
            "orcid": "0000-0002-1825-0097",
            "salutation": "Prof.",
            "phone_country_code": "+00",
            "phone_number": "synthetic-phone",
            "institution_name": "Synthetic University",
            "department": "Synthetic Department",
            "position_title": "Associate Professor",
            "address_line1": "Synthetic Street 1",
            "address_line2": "Synthetic District",
            "city": "Synthetic City",
            "region": "Synthetic Region",
            "postal_code": "000000",
            "country_code": "CN",
            "title": "Associate Professor",
            "preferred_name": "Fang Han",
        },
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="",
        adapter_version="",
    )

    values = local_field_values(data)

    assert values["login_name"] == "synthetic-login"
    assert values["secret"] == "classified-secret"
    assert values["confirm_secret"] == "classified-secret"
    assert values["given_name"] == "Fang"
    assert values["family_name"] == "Han"
    assert values["address_line1"] == "Synthetic Street 1"
    assert values["address_line2"] == "Synthetic District"
    assert values["city"] == "Synthetic City"
    assert values["region"] == "Synthetic Region"
    assert values["postal_code"] == "000000"
    assert values["country_code"] == "CN"
    assert values["phone_number"] == "synthetic-phone"
    assert values["department"] == "Synthetic Department"
