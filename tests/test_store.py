from magnum.models import QUALIFIED, Lead, Message, Review, Template, slugify


def make_lead(name="Delta Rooter", **extra) -> Lead:
    return Lead(business_type="plumber", name=name, city="Sacramento, CA", phone="(916) 555-0142", **extra)


def test_lead_round_trips_with_nested_fields(store):
    saved = store.add_lead(
        make_lead(
            rating=4.8,
            review_count=120,
            hours={"Monday": "7 AM to 6 PM"},
            reviews=[Review("Dana P.", 5, "Fixed the leak same day.")],
            photos=["1/1.jpg"],
        )
    )
    loaded = store.get_lead(saved.id)

    assert loaded.hours == {"Monday": "7 AM to 6 PM"}
    assert loaded.reviews == [Review("Dana P.", 5, "Fixed the leak same day.")]
    assert loaded.photos == ["1/1.jpg"]
    assert loaded.enriched is False


def test_same_business_is_not_saved_twice(store):
    assert store.add_lead(make_lead()) is not None
    assert store.add_lead(make_lead()) is None
    assert len(store.leads("plumber")) == 1


def test_leads_come_back_best_first(store):
    store.add_lead(make_lead("Few Reviews", rating=5.0, review_count=2))
    store.add_lead(make_lead("Well Known", rating=4.7, review_count=300))
    scored = store.add_lead(make_lead("Scored High", rating=3.0, review_count=1))
    store.update_lead(scored.id, score=95, status=QUALIFIED)

    assert [lead.name for lead in store.leads("plumber")] == ["Scored High", "Well Known", "Few Reviews"]
    assert [lead.name for lead in store.leads("plumber", [QUALIFIED])] == ["Scored High"]
    assert store.counts("plumber") == {"new": 2, "qualified": 1}


def test_first_ready_template_is_the_active_one(store):
    for name in ("harbor", "copper"):
        store.add_template(Template("plumber", name, f"/tmp/{name}"))
    store.add_template(Template("plumber", "harbor", "/moved/harbor"))  # registering again only updates the path

    store.retire_template("plumber", "harbor", sold_to="Delta Rooter")

    assert [t.name for t in store.templates("plumber")] == ["copper"]
    retired = [t for t in store.templates("plumber", status=None) if t.status == "retired"]
    assert retired[0].sold_to == "Delta Rooter"
    assert retired[0].path == "/moved/harbor"


def test_contact_messages_newest_first(store):
    store.add_message(Message("delta-rooter", "Ana", "ana@example.com", "", "Do you do water heaters?"))
    store.add_message(Message("delta-rooter", "Ben", "ben@example.com", "", "Need a quote."))

    assert [m.name for m in store.messages("delta-rooter")] == ["Ben", "Ana"]


def test_slugify():
    assert slugify("Bonfe's Plumbing, Heating & Air", "St. Paul, MN") == "bonfe-s-plumbing-heating-air-st-paul-mn"
