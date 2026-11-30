import json
import time

import pytest

from app import auth, links, placement


TOKEN = "123456:TEST-token"


def signed(fields: dict, token=TOKEN) -> str:
    import urllib.parse
    h = auth.sign(fields, token)
    return urllib.parse.urlencode({**fields, "hash": h})


def test_init_data_ok():
    f = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 7, "first_name": "Ann"}),
         "start_param": "g1001234567890", "query_id": "x"}
    d = auth.check(signed(f), TOKEN)
    assert d["user"]["id"] == 7 and d["start_param"] == "g1001234567890"


def test_init_data_forged_chat_rejected():
    f = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 7}), "start_param": "g1"}
    s = signed(f).replace("start_param=g1", "start_param=g2")
    with pytest.raises(auth.AuthError):
        auth.check(s, TOKEN)


def test_init_data_other_bot_rejected():
    f = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 7})}
    with pytest.raises(auth.AuthError):
        auth.check(signed(f, "999:other"), TOKEN)


def test_init_data_expired():
    f = {"auth_date": str(int(time.time()) - 90000), "user": json.dumps({"id": 7})}
    with pytest.raises(auth.AuthError):
        auth.check(signed(f), TOKEN)


def test_links():
    assert links.message_link(-1001234567890, None, True, 55, 60) == "https://t.me/c/1234567890/55/60"
    assert links.message_link(-1001234567890, None, False, 0, 60) == "https://t.me/c/1234567890/60"
    assert links.message_link(-1001234567890, "mygroup", True, 55, 60) == "https://t.me/mygroup/55/60"
    assert links.message_link(-4567, None, False, 0, 60) is None   # обычная группа
    assert links.decode_chat_key(links.chat_key(-1001234567890)) == -1001234567890
    assert links.decode_chat_key("g12;drop") is None
    assert links.app_link("noo_bot", "map", -100123) == "https://t.me/noo_bot/map?startapp=g100123"


def ex(mid, reply=None, thread=None, topic_start=False):
    return {"message_id": mid, "thread_id": thread, "reply_to": reply, "reply_is_topic_start": topic_start,
            "author_id": 1, "author_name": "A", "text": "x", "date": 0}


def test_resolve_forum():
    # сообщение в теме без явного ответа: Telegram ставит reply на «тема создана»
    assert placement.resolve(ex(10, reply=5, thread=5, topic_start=True), True, None) == (5, None)
    assert placement.resolve(ex(11, reply=10, thread=5), True, None) == (5, 10)
    assert placement.resolve(ex(12), True, None) == (0, None)


def test_resolve_plain_group():
    table = {100: ("topic", 100), 101: ("msg", 100)}
    look = table.get
    assert placement.resolve(ex(101, reply=100), False, look) == (100, None)
    assert placement.resolve(ex(102, reply=101), False, look) == (100, 101)
    assert placement.resolve(ex(103), False, look) == (0, None)
    assert placement.resolve(ex(104, reply=999), False, look) == (0, None)


def test_extract_skips_bots_and_commands():
    base = {"message_id": 1, "chat": {"id": -1}, "date": 0, "from": {"id": 2, "first_name": "B"}}
    assert placement.extract({**base, "text": "/topic x"}) is None
    assert placement.extract({**base, "text": "hi", "from": {"id": 3, "is_bot": True}}) is None
    assert placement.extract({**base, "photo": [{}]}) is None
    assert placement.extract({**base, "caption": "фото с подписью про дело"})["text"].startswith("фото")


def test_heuristic():
    assert placement.heuristic("ок", None)["kind"] == "noise"
    assert placement.heuristic("А кто платит за перевод документов?", None)["kind"] == "question"
    assert placement.heuristic("Платит сам заявитель, бесплатно только в консульстве.", "question")["relation"] == "answer"


def test_synth_drops_unknown_ids():
    from app import ai
    msgs = [{"message_id": 1, "author_id": 10}, {"message_id": 2, "author_id": 11}, {"message_id": 3, "author_id": 10}]
    out = ai._clean_synth({"summary": "s", "positions": [
        {"title": "A", "message_ids": [1, 3, 777]}, {"title": "B", "message_ids": [999]}],
        "open_questions": [{"text": "q", "message_id": 2}, {"text": "fake", "message_id": 555}],
        "conclusions": []}, msgs)
    assert [p["title"] for p in out["positions"]] == ["A"]
    assert out["positions"][0]["people"] == 1 and out["positions"][0]["message_ids"] == [1, 3]
    assert [q["message_id"] for q in out["open_questions"]] == [2]


def test_filler_is_noise_but_short_points_are_not():
    for t in ["Ого, завидую 😍", "+1", "ахахах", "Ну класс!", "согласен!"]:
        assert placement.is_noise(t), t
    for t in ["Виза около 80 евро", "А виза нужна?", "+1 к Кейптауну, дешевле выйдет"]:
        assert not placement.is_noise(t), t


def test_synth_links_poll_options():
    from app import ai
    msgs = [{"message_id": 1, "author_id": 10}, {"message_id": 2, "author_id": 11}]
    polls = [{"id": "P", "question": "Куда?", "options": [{"text": "А", "votes": 3}, {"text": "Б", "votes": 1}]}]
    out = ai._clean_synth({"positions": [
        {"title": "А", "message_ids": [1], "poll": {"poll_id": "P", "option": 0}},
        {"title": "Б", "message_ids": [2], "poll": {"poll_id": "P", "option": 7}},
        {"title": "В", "message_ids": [2], "poll": {"poll_id": "X", "option": 0}}]}, msgs, polls)
    assert out["positions"][0]["poll"] == {"poll_id": "P", "option": 0}
    assert "poll" not in out["positions"][1] and "poll" not in out["positions"][2]
    assert out["participants"] == 2 and out["with_position"] == 2


def test_start_param_with_topic_and_regions():
    from app import regions
    assert links.decode_start("g1001234567890_t500") == (-1001234567890, 500)
    assert links.decode_start("g100123") == (-100123, None)
    assert links.app_link("b", "map", -100123, 5).endswith("startapp=g100123_t5")
    assert regions.clean(["Херсонская обл.", "Польша"]) == ["Херсонская обл.", "Польша"]
    assert regions.clean(["Херсонская обл.", "Польша", "Киев"]) is None
    assert regions.clean([]) is None and regions.clean(["Атлантида"]) is None
