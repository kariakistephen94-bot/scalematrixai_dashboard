from app.services.reply_kind import classify_reply


def test_greeting_templates_are_automated_even_when_they_arrive_late():
    late = 3 * 3600
    for text in ('HELLO 👋👋👋  Welcome, THE AESTHETIC CLINIC (TAC) is excited to serve you with professional aesthetic services.',
                 'Welcome To 1705Medspa, Thank you for contacting us.',
                 'Hi, welcome! We are so happy to serve you today'):
        assert classify_reply(text, late)[0] == 'auto', text


def test_people_are_still_people():
    late = 3 * 3600
    for text in ('Yes', 'Ok', 'Good evening', "You're welcome. Kindly tell us how we may serve you", 'Yes please send the demo', 'not interested, thanks'):
        assert classify_reply(text, late)[0] == 'human', text
