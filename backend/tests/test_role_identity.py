"""The company and title a role is keyed on. One employer under any spelling of its name is one company;
a board's "Job opportunity" wrapper is not part of the title; a board row filed under the board's own name
takes the employer from its link. Non-Latin names keep their letters, so two of them never share a key."""
from backend.scraper._shared.same_role import company_key, role_company, role_hash, title_key

VAST_LINK = "https://vastdata.com/careers/co/tel-aviv/58.D1A/senior-infrastructure-developer/all/"
COMEET_LINK = "https://www.comeet.com/jobs/vastdata/43.001/senior-infrastructure-developer/58.D1A"


def test_one_employer_spelled_with_or_without_spaces_is_one_company():
    assert {company_key(n) for n in ("VAST Data", "Vastdata", "vast-data", "VAST Data Ltd.")} == {"vastdata"}


def test_fullwidth_letters_fold_to_the_same_company():
    assert company_key("Ｚｉｌｃｈ") == company_key("Zilch") == "zilch"


def test_non_latin_names_keep_their_letters_so_they_stay_apart():
    assert company_key("ΖΙΚΟ ΑΕ") not in ("", company_key("אביבית דבוש"))
    assert title_key("מהנדס תוכנה") != ""
    assert title_key("מהנדס תוכנה") != title_key("מנהל מוצר")


def test_a_job_opportunity_wrapper_and_the_company_are_not_part_of_the_title():
    assert title_key("Job opportunity: Senior Infrastructure Developer at VAST Data", "VAST Data") == \
        title_key("Senior Infrastructure Developer")


def test_an_at_phrase_is_kept_unless_it_names_the_company():
    assert title_key("Engineer at Scale", "Acme") != title_key("Engineer")
    assert title_key("Engineer at Acme", "Acme") == title_key("Engineer")


def test_a_board_row_filed_under_the_board_takes_the_employer_from_its_link():
    assert role_company("Comeet", COMEET_LINK) == "Vastdata"
    assert role_hash("Comeet", "Job opportunity: Senior Infrastructure Developer at VAST Data", COMEET_LINK) == \
        role_hash("VAST Data", "Senior Infrastructure Developer", VAST_LINK)


def test_a_company_that_is_not_a_board_keeps_its_own_name():
    greenhouse = "https://boards.greenhouse.io/zeta/jobs/1"
    assert role_company("Acme", greenhouse) == "Acme"
    assert role_hash("Acme", "Senior Engineer", greenhouse) == role_hash("Acme", "Senior Engineer")


def test_a_board_row_on_another_employers_board_is_another_company():
    other = "https://www.comeet.com/jobs/otherco/43.002/senior-infrastructure-developer/58.D1B"
    assert role_hash("Comeet", "Senior Infrastructure Developer", other) != \
        role_hash("VAST Data", "Senior Infrastructure Developer", VAST_LINK)
