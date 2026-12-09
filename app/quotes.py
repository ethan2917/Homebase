"""Daily Stoic quote. Public-domain translations: Marcus Aurelius (George Long, 1862),
Seneca's Letters (Richard Gummere, 1917-25), Epictetus (George Long, 1877),
Epicurus (R. D. Hicks, 1925). Epicurus was not a Stoic, but Seneca quoted him often."""
import datetime as dt

QUOTES = [
    ("Such as are your habitual thoughts, such also will be the character of your mind; for the soul is dyed by the thoughts.", "Marcus Aurelius", "Meditations 5.16"),
    ("Very little indeed is necessary for living a happy life.", "Marcus Aurelius", "Meditations 7.67"),
    ("No longer talk at all about the kind of man that a good man ought to be, but be such.", "Marcus Aurelius", "Meditations 10.16"),
    ("The best way of avenging thyself is not to become like the wrong doer.", "Marcus Aurelius", "Meditations 6.6"),
    ("If it is not right, do not do it: if it is not true, do not say it.", "Marcus Aurelius", "Meditations 12.17"),
    ("The universe is transformation: life is opinion.", "Marcus Aurelius", "Meditations 4.3"),
    ("Do every act of thy life as if it were the last.", "Marcus Aurelius", "Meditations 2.5"),
    ("Look within. Within is the fountain of good, and it will ever bubble up, if thou wilt ever dig.", "Marcus Aurelius", "Meditations 7.59"),
    ("Men exist for the sake of one another. Teach them then or bear with them.", "Marcus Aurelius", "Meditations 8.59"),
    ("How much more grievous are the consequences of anger than the causes of it.", "Marcus Aurelius", "Meditations 11.18"),
    ("Confine thyself to the present.", "Marcus Aurelius", "Meditations 7.29"),
    ("Everything is only for a day, both that which remembers and that which is remembered.", "Marcus Aurelius", "Meditations 4.35"),
    ("The art of life is more like the wrestler's art than the dancer's.", "Marcus Aurelius", "Meditations 7.61"),
    ("Loss is nothing else than change.", "Marcus Aurelius", "Meditations 9.35"),
    ("When thou hast been compelled by circumstances to be disturbed in a manner, quickly return to thyself.", "Marcus Aurelius", "Meditations 6.11"),
    ("Nothing, Lucilius, is ours, except time.", "Seneca", "Letters 1"),
    ("While we are postponing, life speeds by.", "Seneca", "Letters 1"),
    ("It is not the man who has too little, but the man who craves more, that is poor.", "Seneca", "Letters 2"),
    ("Everywhere means nowhere.", "Seneca", "Letters 2"),
    ("Associate with those who will make a better man of you.", "Seneca", "Letters 7"),
    ("Men learn while they teach.", "Seneca", "Letters 7"),
    ("We are more often frightened than hurt; and we suffer more from imagination than from reality.", "Seneca", "Letters 13"),
    ("No man was ever wise by chance.", "Seneca", "Letters 76"),
    ("As long as you live, keep learning how to live.", "Seneca", "Letters 76"),
    ("Begin at once to live, and count each separate day as a separate life.", "Seneca", "Letters 101"),
    ("Some things are in our power, and others are not.", "Epictetus", "Enchiridion 1"),
    ("Men are disturbed not by the things which happen, but by the opinions about the things.", "Epictetus", "Enchiridion 5"),
    ("Seek not that the things which happen should happen as you wish; but wish the things which happen to be as they are, and you will have a tranquil flow of life.", "Epictetus", "Enchiridion 8"),
    ("First say to yourself what you would be; and then do what you have to do.", "Epictetus", "Discourses 3.23"),
    ("It is impossible for a man to begin to learn that which he thinks that he knows.", "Epictetus", "Discourses 2.17"),
    ("Do not spoil what you have by desiring what you have not.", "Epicurus", "Vatican Sayings 35"),
    ("Of all the means which wisdom acquires to ensure happiness throughout the whole of life, by far the most important is friendship.", "Epicurus", "Principal Doctrines 27"),
    ("Death is nothing to us.", "Epicurus", "Principal Doctrines 2"),
]


def quote_for(day=None):
    day = day or dt.date.today()
    text, author, source = QUOTES[day.toordinal() % len(QUOTES)]
    return {"text": text, "author": author, "source": source}
