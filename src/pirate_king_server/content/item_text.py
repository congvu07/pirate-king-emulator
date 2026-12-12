"""English for the item texts the Vietnamese client left in Chinese, and clean-ups of its item descriptions.

The client's ``itemconfig.xml`` (in ``assets/xmls/xmls.txt``) was translated to Vietnamese by the repack, except about
220 names and 450 descriptions (later additions: fused devil fruits, the Star Spirit set, titles, choice packs...).
They are put into English here as the package is served (``net/xml_package.py``), phrase by phrase: a text is cut at
sentence ends, line breaks and bracketed parts, each Chinese piece is looked up in ``PHRASES`` with its numbers taken
out (``#``), and the numbers are put back in order (``{0}``, ``{1}``... where English needs another order).

A reseller's advert left in seven items (the "卍-Vô ngôn-卍" set: "...mua game tại LouLx Game", buy the game at
LouLx Game) is replaced by a plain description, and the 卍 decorations are dropped from their names.

Every description, translated or not, is also tidied (``tidy``): Chinese full-width punctuation becomes ASCII, a
literal ``\\n`` (shown as is by the client) becomes the line break the client draws (``&#13;``), a missing space after
a full stop is put back, and doubled spaces are dropped.
"""

from __future__ import annotations

import re

HAN = re.compile(r"[㐀-鿿]")
#: Where a text is cut: line breaks (literal ``\n``, ``&#13;`` / ``&#10;``), sentence ends, bracketed parts.
SPLIT = re.compile(r"(\\n|&#\d+;|[。！；？\n]|【[^】]*】|\[[^\]]*\]|<[^>]*>|(?<=[a-zà-ỹ.!)]) (?=[㐀-鿿]))")
NUM = re.compile(r"\d+(?:\.\d+)?")
#: Attributes of an ``<item>`` that hold text shown to the player.
TEXT_ATTRIBUTES = re.compile(r"^(name|info|info_\d+|mist_dem\d+|skillName)$")

_ATK = "Phys ATK +#%, Phys DEF +#%, Lethal ATK +#%, Lethal DEF +#%, Magic ATK +#%, Magic DEF +#%, HP +#%"
_SKILLS = ", after evolving it learns # skills, up to # skills, skill level cap: Lv.#"
_STATS7 = "Phys ATK +#, Lethal ATK +#, Magic ATK +#, Phys DEF +#, Lethal DEF +#, Magic DEF +#, HP +#"
_TITLE = 'Use to get the title "{}", earned by taking part in events'
_CHOICE_3 = "use to choose one of: Chopper Crane Fragment x#, Hoe Fragment x#, Fenrir Wolf Fragment x#"

#: Chinese phrase (numbers as ``#``) -> English (``#`` in the same order, or ``{n}`` by position).
PHRASES: dict[str, str] = {
    "#修罗色": "# Asura Haki",
    "#声望": "# Prestige",
    "#招募值": "# Recruit Points",
    "#星精灵选择包": "#-Star Spirit Choice Pack",
    "#星精灵选择包，使用后可定向从豆豆、朵朵、果果中选择一件":
        "#-Star Spirit Choice Pack: use to choose one of Doudou, Duoduo or Guoguo",
    "#月#日君乐": "{0}/{1} Joy",
    "#果实经验": "# Fruit EXP",
    "#武装色": "# Armament Haki",
    "#级橙色宝物选择包": "Lv.# Orange Treasure Choice Pack",
    "#级橙色宝物选择包，使用后可以选择#级橙色宝物#件": "Lv.# Orange Treasure Choice Pack: use to choose # Lv.# orange "
                                                  "treasure(s)",
    "#见闻色": "# Observation Haki",
    "#霸王色": "# Conqueror's Haki",
    "(以上所有效果对普攻和怒攻都适用）": "(all the effects above apply to normal and rage attacks)",
    "(免疫魅惑状态）": "(immune to Charm)",
    "(猴猴形态)变身成猴子，机智活泼，身手灵活，快速移动和闪避能力非常高":
        "(Monkey form) Turns into a monkey: quick-witted and nimble, with very high speed and evasion",
    "(血量低于一定值时会进入狂暴状态)": "(goes berserk when HP falls below a certain level)",
    "[三叶虫·雄鹰]": "[Trilobite·Eagle]",
    "[乐器果实]": "[Instrument Fruit]",
    "[净化·知识]": "[Purify·Knowledge]",
    "[净化·长刃]": "[Purify·Long Blade]",
    "[创世]": "[Genesis]",
    "[卍-Vô Ngôn-卍]": "[卍-Vô Ngôn-卍]",
    "[变装果实]": "[Disguise Fruit]",
    "[复仇·巨蓝鲛]": "[Vengeance·Great Blue Shark]",
    "[天使]": "[Angel]",
    "[巨蓝鲛·自由]": "[Great Blue Shark·Freedom]",
    "[彩虹·猫猫]": "[Rainbow·Cat-Cat]",
    "[模拟·漩涡]": "[Mimic·Vortex]",
    "[模拟·狮鹫]": "[Mimic·Griffin]",
    "[武器果实]": "[Weapon Fruit]",
    "[毒毒果实]": "[Venom-Venom Fruit]",
    "[测试果实#]": "[Test Fruit #]",
    "[温泉·真空]": "[Hot Spring·Vacuum]",
    "[漩涡·黑洞]": "[Vortex·Black Hole]",
    "[灵灵果实]": "[Hollow-Hollow Fruit]",
    "[猫猫·停止]": "[Cat-Cat·Stop]",
    "[猴猴·停止]": "[Monkey-Monkey·Stop]",
    "[猴猴·彩虹]": "[Monkey-Monkey·Rainbow]",
    "[猴猴·知识]": "[Monkey-Monkey·Knowledge]",
    "[獾獾·昆虫]": "[Badger-Badger·Insect]",
    "[琥珀·昆虫]": "[Amber·Insect]",
    "[甜甜果实]": "[Sweet-Sweet Fruit]",
    "[瘟疫·模拟]": "[Plague·Mimic]",
    "[盾牌·泰坦]": "[Shield·Titan]",
    "[盾牌·雄鹰]": "[Shield·Eagle]",
    "[知识·彩虹]": "[Knowledge·Rainbow]",
    "[磁铁果实]": "[Magnet Fruit]",
    "[线线果实]": "[String-String Fruit]",
    "[自由·模拟]": "[Freedom·Mimic]",
    "[自由·火箭]": "[Freedom·Rocket]",
    "[自由·狮鹫]": "[Freedom·Griffin]",
    "[自由·黑洞]": "[Freedom·Black Hole]",
    "[自由果实]": "[Freedom Fruit]",
    "[花精·巨蓝鲛]": "[Flower Spirit·Great Blue Shark]",
    "[迷你果实]": "[Mini-Mini Fruit]",
    "[金猴果实]": "[Golden Monkey Fruit]",
    "[长刃·飞马]": "[Long Blade·Pegasus]",
    "[雄鹰·巨蓝鲛]": "[Eagle·Great Blue Shark]",
    "[雄鹰·火箭]": "[Eagle·Rocket]",
    "[雄鹰·雪怪]": "[Eagle·Yeti]",
    "[震震果实]": "[Tremor-Tremor Fruit]",
    "[飞马·停止]": "[Pegasus·Stop]",
    "[飞马·知识]": "[Pegasus·Knowledge]",
    "[黑洞·模拟]": "[Black Hole·Mimic]",
    "[黑洞·雪怪]": "[Black Hole·Yeti]",
    "【#级】": "[Lv.#]",
    "【万圣节】": "[Halloween]",
    "【机械革命】": "[Mech Revolution]",
    "【猴年春节】": "[Year of the Monkey]",
    "【银炽圣诞】": "[Silver Christmas]",
    "三叶虫·雄鹰果实": "Trilobite·Eagle Fruit",
    "上# giảm #% (Số lần có tác dụng nhiều nhất có thể tăng lên đến # lần)":
        "thứ # trở lên giảm #% (Số lần có tác dụng nhiều nhất có thể tăng lên đến # lần)",
    "上场前#回合免疫必杀伤害": "Immune to Lethal damage for the first # turns in battle",
    "上场时就拥有怒气#点怒气": "Starts the battle with # Rage",
    "上场第#、#次受到普通攻击伤害和第#、#次受到怒气攻击伤害分别减少#%":
        "Damage from the #th and #th normal attacks and the #th and #th rage attacks taken is reduced by #%",
    "上场第#、#次受到普通攻击伤害和第#、#次受到怒气攻击伤害分别减少#%(效果可以和雪怪、停止等减伤效果叠加）":
        "Damage from the #th and #th normal attacks and the #th and #th rage attacks taken is reduced by #% "
        "(stacks with the damage reduction of Yeti, Stop and the like)",
    "上场第#回合#%免疫冰冻状态，果实升级到#级后第#回合有概率免疫冰冻状态":
        "Turn #: #% immune to Freeze; from fruit Lv.#, turn # has a chance of immunity to Freeze",
    "上场第#回合#%免疫冰冻状态，第#回合有#%概率免疫冰冻状态":
        "Turn #: #% immune to Freeze; turn #: #% chance of immunity to Freeze",
    "上场第#回合#%免疫眩晕状态，果实升级到#级后第#回合有概率免疫眩晕状态":
        "Turn #: #% immune to Stun; from fruit Lv.#, turn # has a chance of immunity to Stun",
    "上场第#回合#%免疫眩晕状态，第#回合#%免疫眩晕状态": "Turn #: #% immune to Stun; turn #: #% immune to Stun",
    "上场第#回合#%免疫眩晕状态，第#回合有#%概率免疫眩晕状态":
        "Turn #: #% immune to Stun; turn #: #% chance of immunity to Stun",
    "上场第#回合#%免疫石化状态，果实升级到#级后第#回合有概率免疫石化状态":
        "Turn #: #% immune to Petrify; from fruit Lv.#, turn # has a chance of immunity to Petrify",
    "上场第#回合#%免疫石化状态，第#回合#%免疫石化状态": "Turn #: #% immune to Petrify; turn #: #% immune to Petrify",
    "上场第#回合#%免疫石化状态，第#回合有#%概率免疫石化状态":
        "Turn #: #% immune to Petrify; turn #: #% chance of immunity to Petrify",
    "上场第#回合#%免疫魅惑状态，果实升级到#级后第#回合有概率免疫魅惑状态":
        "Turn #: #% immune to Charm; from fruit Lv.#, turn # has a chance of immunity to Charm",
    "上场第#回合#%免疫魅惑状态，第#回合#%免疫魅惑状态": "Turn #: #% immune to Charm; turn #: #% immune to Charm",
    "上场第#回合#%免疫魅惑状态，第#回合有#%概率免疫魅惑状态":
        "Turn #: #% immune to Charm; turn #: #% chance of immunity to Charm",
    "上场第#回合#%免疫麻痹状态，果实升级到#级后第#回合有概率免疫麻痹状态":
        "Turn #: #% immune to Paralysis; from fruit Lv.#, turn # has a chance of immunity to Paralysis",
    "上场第#回合#%免疫麻痹状态，第#回合#%免疫麻痹状态":
        "Turn #: #% immune to Paralysis; turn #: #% immune to Paralysis",
    "上场第#回合#%免疫麻痹状态，第#回合有#%概率免疫麻痹状态":
        "Turn #: #% immune to Paralysis; turn #: #% chance of immunity to Paralysis",
    "上场第#回合#%概率免疫冰冻状态，果实升级到#级后第#回合有概率免疫冰冻状态":
        "Turn #: #% chance of immunity to Freeze; from fruit Lv.#, turn # also has a chance",
    "上场第#回合#%概率免疫眩晕状态，果实升级到#级后第#回合有概率免疫眩晕状态":
        "Turn #: #% chance of immunity to Stun; from fruit Lv.#, turn # also has a chance",
    "上场第#回合#%概率免疫石化状态，果实升级到#级后第#回合有概率免疫石化状态":
        "Turn #: #% chance of immunity to Petrify; from fruit Lv.#, turn # also has a chance",
    "上场第#回合#%概率免疫魅惑状态，果实升级到#级后第#回合有概率免疫魅惑状态":
        "Turn #: #% chance of immunity to Charm; from fruit Lv.#, turn # also has a chance",
    "上场第#次攻击造成伤害增加#%": "The #th attack in battle deals #% more damage",
    "与雷利同时出战，路飞生命+#%，必杀攻击+#%，且额外增加狂暴效果":
        "Fighting together with Rayleigh: Luffy gets HP +#%, Lethal ATK +#% and goes berserk",
    "世界主宰": "Ruler of the World",
    "世界最強，最接近海賊王男人，曾和哥爾·D·羅傑戰鬥過，亦是最接近OnePiece男人":
        "The strongest man in the world, the one closest to being Pirate King; he once fought Gol D. Roger and is "
        "the man closest to the One Piece",
    "世界最强防御": "World's Strongest Defense",
    "中选择获得一种": "choose one",
    "临春绿意，福泽绵绵": "Spring greenery and endless blessings",
    "乐器果实": "Instrument Fruit",
    "传教士": "Missionary",
    "佩饰水晶": "Accessory Crystal",
    "使用后可从": "Use to choose from ",
    "使用后可以": "Use to ",
    "使用后可获得\"#月#日君乐\"称号，通过参加活动获得":
        'Use to get the title "{0}/{1} Joy", earned by taking part in events',
    "使用后可获得\"世界主宰\"称号，通过参与活动并取得第一可获得":
        'Use to get the title "Ruler of the World", earned by winning first place in an event',
    "使用后可获得\"世界最强防御\"称号，通过参加活动获得": _TITLE.format("World's Strongest Defense"),
    "使用后可获得\"传教士\"称号，通过参加活动获得": _TITLE.format("Missionary"),
    "使用后可获得\"勇敢海上战士\"称号，通过参加活动获得": _TITLE.format("Brave Sea Warrior"),
    "使用后可获得\"同花顺\"称号，通过参加活动获得": _TITLE.format("Straight Flush"),
    "使用后可获得\"圣诞大乐会\"称号，通过参加活动获得": _TITLE.format("Christmas Party"),
    "使用后可获得\"圣诞祈愿\"称号，通过参加活动获得": _TITLE.format("Christmas Wish"),
    "使用后可获得\"奇迹之人\"称号，通过参加活动获得": _TITLE.format("Miracle Worker"),
    "使用后可获得\"寻宝达人\"称号，通过“精灵寻宝”获得":
        'Use to get the title "Treasure Hunter", earned in "Spirit Treasure Hunt"',
    "使用后可获得\"排行榜猎手\"称号，通过参加活动获得": _TITLE.format("Ranking Hunter"),
    "使用后可获得\"旦旦快乐\"称号，通过参加活动获得": _TITLE.format("Happy New Year"),
    "使用后可获得\"春意\"称号，通过参加活动获得": _TITLE.format("Spring Spirit"),
    "使用后可获得\"格斗冠军\"称号，通过参加活动获得": _TITLE.format("Fighting Champion"),
    "使用后可获得\"欢乐圣诞\"称号，通过参加活动获得": _TITLE.format("Merry Christmas"),
    "使用后可获得\"欢喜双蛋\"称号，通过参加活动获得": _TITLE.format("Double Holiday Joy"),
    "使用后可获得\"海鸣\"称号，通过参加活动获得": _TITLE.format("Sea Roar"),
    "使用后可获得\"猛兽使\"称号，通过参加活动获得": _TITLE.format("Beast Master"),
    "使用后可获得\"甜美情人\"称号，通过参加活动获得": _TITLE.format("Sweet Valentine"),
    "使用后可获得\"粉色比号\"称号，获得宠物“桃红蜂”后获得":
        'Use to get the title "Pink Bee", earned by getting the pet "Pink Bee"',
    "使用后可获得\"红帽子老人\"称号，通过参加活动获得": _TITLE.format("Old Man in a Red Hat"),
    "使用后可获得\"绝对防御\"称号，通过参加活动获得": _TITLE.format("Absolute Defense"),
    "使用后可获得\"赤鬼\"称号，通过参加活动获得": _TITLE.format("Red Ogre"),
    "使用后可获得\"路飞船长\"称号，百度贴吧“热海吧”专属活动获得":
        'Use to get the title "Captain Luffy", from a fan-forum event',
    "使用后可获得\"金猴子\"称号，通过参加活动获得": _TITLE.format("Golden Monkey"),
    "使用后可获得\"金猴献桃\"称号，通过参加百度贴吧“热海吧”专属活动获得":
        'Use to get the title "Golden Monkey\'s Peach", from a fan-forum event',
    "使用后可获得\"金猴献瑞\"称号，通过参加活动获得": _TITLE.format("Golden Monkey's Blessing"),
    "使用后可获得\"青鬼\"称号，通过参加活动获得": _TITLE.format("Blue Ogre"),
    "使用后可获得\"驯兽师\"称号，通过参加活动获得": _TITLE.format("Beast Tamer"),
    "使用后可获得\"鬼人\"称号，通过参加活动获得": _TITLE.format("Demon"),
    "使用后可获得\"鬼竹\"称号，通过参加活动获得": _TITLE.format("Demon Bamboo"),
    "使用后可获得\"魔犬\"称号，通过参加活动获得": _TITLE.format("Hellhound"),
    "使用后获得": "Use to get ",
    "使用后获得#伙伴招募值": "Use to get # crewmate recruit points",
    "使用后获得#修罗色": "Use to get # Asura Haki",
    "使用后获得#声望": "Use to get # Prestige",
    "使用后获得#宝石经验，可以将一个#星宝石从#级升级到#级以上":
        "Use to get # gem EXP, enough to raise a #-star gem from Lv.# to Lv.# or more",
    "使用后获得#果实经验，可用于果实升级": "Use to get # fruit EXP, used to level up devil fruits",
    "使用后获得#武装色霸气值": "Use to get # Armament Haki points",
    "使用后获得#见闻色霸气值": "Use to get # Observation Haki points",
    "使用后获得#霸气值": "Use to get # Haki points",
    "使用后获得#霸王色霸气值": "Use to get # Conqueror's Haki points",
    "使目标中毒#回合": "Poisons the target for # turn(s)",
    "使目标封印治疗#回合": "Blocks the target's healing for # turn(s)",
    "使目标沉默一回合": "Silences the target for 1 turn",
    "使目标混乱#回合": "Confuses the target for # turn(s)",
    "使目标灼烧#回合": "Burns the target for # turn(s)",
    "使目标脱力#回合#级上限": "Exhausts the target for # turn(s). Max Lv.#",
    "借助融合剂融合而成复合果实，继承了融合前效果":
        "A compound fruit made with a fusion agent; it keeps the effects of the fruits fused",
    "克劳德": "Claude",
    "免疫所有负面状态": "Immune to all negative states",
    "免疫沉默buff，普通攻击有#%概率回复己方其他伙伴#点怒气":
        "Immune to Silence; normal attacks have a #% chance to give the other crewmates # Rage",
    "免疫沉默buff，普通攻击有#%概率回复己方其他伙伴#点怒气阿普在场时，己方全体伙伴每回合额外回复#点怒气":
        "Immune to Silence; normal attacks have a #% chance to give the other crewmates # Rage. While Apoo is in "
        "battle, the whole crew regains # more Rage each turn",
    "免疫脱力状态(脱力状态下无法积累怒气)": "Immune to Exhaustion (an exhausted crewmate cannot build up Rage)",
    "净化·知识果实": "Purify·Knowledge Fruit",
    "净化·长刃果实": "Purify·Long Blade Fruit",
    "出身南海海贼，两年前“超新星”中赏金最高": "A pirate from the South Blue; two years ago he had the highest bounty "
                                               "of the Supernovas",
    "初始怒气+#": "Starting Rage +#",
    "初始怒气+#,所有攻击#%眩晕目标#回合": "Starting Rage +#; every attack has a #% chance to stun the target for # "
                                       "turn(s)",
    "初始怒气+#,所有攻击#%魅惑目标#回合": "Starting Rage +#; every attack has a #% chance to charm the target for # "
                                       "turn(s)",
    "力量 +#%": "Strength +#%",
    "勇敢海上战士": "Brave Sea Warrior",
    "卍-Vô ngôn chiến giáp-卍": "卍-Vô ngôn chiến giáp-卍",
    "卍-Vô ngôn chiến khôi-卍": "卍-Vô ngôn chiến khôi-卍",
    "卍-Vô ngôn giới-卍": "卍-Vô ngôn giới-卍",
    "卍-Vô ngôn kiếm-卍": "卍-Vô ngôn kiếm-卍",
    "卍-Vô ngôn liên-卍": "卍-Vô ngôn liên-卍",
    "卍-Vô ngôn ma thạch-卍": "卍-Vô ngôn ma thạch-卍",
    "卍-Vô ngôn phi phong-卍": "卍-Vô ngôn phi phong-卍",
    "变装果实": "Disguise Fruit",
    "可为其他宝石提供巨大能量，融合后获得#经验": "Gives other gems a great deal of energy: fusing it gives # EXP",
    "可以像提线木偶一样操控别人，切割敌人身体，系在云上然后在空中飞翔，或将线变成鞭子或棍子用于战斗":
        "Controls others like puppets on strings, slices enemies, ties strings to the clouds to fly, or turns them "
        "into whips and clubs to fight with",
    "可以制造毒气毒液，连墙壁都可以被腐蚀": "Makes poison gas and venom strong enough to eat through walls",
    "可以将自身一部分变化成武器，武器种类繁多": "Turns parts of the body into weapons of every kind",
    "可以将身体任何部位都可以变成乐器，透过不同演奏产生不同音波攻击能对人体造成不同伤害":
        "Turns any part of the body into an instrument; each tune makes a different sound-wave attack with a "
        "different effect on the body",
    "可改变目标重力，还可以把重力形成斥力，弹开对手攻击":
        "Changes the target's gravity, and can turn gravity into repulsion to knock attacks away",
    "可用于在恶魔商店兑换伙伴或其他材料": "Can be exchanged for crewmates or other materials in the Devil Shop",
    "可缩小自身身体大小，拥有能力者原有“大小”“#毫米”以及“#厘米”三种大小":
        'Shrinks the body: the user has three sizes, normal, "# mm" and "# cm"',
    "司超测试果实专用": "Test fruit (developer only)",
    "同花顺": "Straight Flush",
    "吸收了#个影子获得巨大力量莫利亚，几乎已经丧失了本身意志，处于自取灭亡状态":
        "Moria, grown huge from # absorbed shadows, has nearly lost his own will and is destroying himself",
    "回合结束后，魔法攻击提升#%，效果最多可叠加#次": "At the end of each turn, Magic ATK +#% (stacks up to # times)",
    "圣歌心钻": "Hymn Heart Diamond",
    "圣盾之钻": "Holy Shield Diamond",
    "圣诞大乐会": "Christmas Party",
    "圣诞祈愿": "Christmas Wish",
    "在海軍眼裡被視之為“海之王者”": 'The Marines see him as the "King of the Sea"',
    "坐骑碎片选择包（中）": "Mount Fragment Choice Pack (M)",
    "坐骑碎片选择包（中），使用后可以从乔巴吊车碎片*#、霍艾碎片*#、芬里尔狼碎片*#":
        "Mount Fragment Choice Pack (M): " + _CHOICE_3,
    "坐骑碎片选择包（大）": "Mount Fragment Choice Pack (L)",
    "坐骑碎片选择包（大），使用后可以从乔巴吊车碎片*#、霍艾碎片*#、芬里尔狼碎片*#":
        "Mount Fragment Choice Pack (L): " + _CHOICE_3,
    "坐骑碎片选择包（小）": "Mount Fragment Choice Pack (S)",
    "坐骑碎片选择包（小），使用后可以从乔巴吊车碎片*#、霍艾碎片*#、芬里尔狼碎片*#":
        "Mount Fragment Choice Pack (S): " + _CHOICE_3,
    "坚韧": "Tenacity",
    "塞拉": "Sera",
    "增加初始怒气（初始怒气为伙伴上场时就有怒气）":
        "More starting Rage (the Rage a crewmate has when the battle starts)",
    "复仇·巨蓝鲛果实": "Vengeance·Great Blue Shark Fruit",
    "复苏": "Revival",
    "天使之锤很好诠释了正义含义，那就是力量和胜利":
        "The Angel's Hammer shows what justice means: strength and victory",
    "天使指环改良版": "Angel Ring (Improved)",
    "天使斗篷改良版": "Angel Cloak (Improved)",
    "天使法杖改良版": "Angel Staff (Improved)",
    "天使神炽刃": "Angel Blazing Blade",
    "天使羽织改良版": "Angel Haori (Improved)",
    "天使行者改良版": "Angel Walkers (Improved)",
    "天使项链改良版": "Angel Necklace (Improved)",
    "天渡之钻": "Sky Crossing Diamond",
    "天罚之钻": "Divine Punishment Diamond",
    "天赋：+#%物攻，+#%物防，+#%必攻，+#%必防，+#%魔攻，+#%魔防，+#%生命，+#水攻击，+#所有天赋,进化后可领悟#个技能，最多拥有#个技能，技能等级上限：#级":  # noqa: E501
        "Talents: " + _ATK + ", Water ATK +#, all talents +#" + _SKILLS,
    "天赋：+#%物攻，+#%物防，+#%必攻，+#%必防，+#%魔攻，+#%魔防，+#%生命，+#雷攻击，+#所有天赋,进化后可领悟#个技能，最多拥有#个技能，技能等级上限：#级":  # noqa: E501
        "Talents: " + _ATK + ", Thunder ATK +#, all talents +#" + _SKILLS,
    "天赋：+#%物攻，+#%物防，+#%必攻，+#%必防，+#%魔攻，+#%魔防，+#%生命，+#风攻击，+#所有天赋":
        "Talents: " + _ATK + ", Wind ATK +#, all talents +#",
    "天赋：+#%物攻，+#%物防，+#%必攻，+#%必防，+#%魔攻，+#%魔防，+#%生命，+#风攻击，+#所有天赋,进化后可领悟#个技能，最多拥有#个技能，技能等级上限：#级":  # noqa: E501
        "Talents: " + _ATK + ", Wind ATK +#, all talents +#" + _SKILLS,
    "奇迹之人": "Miracle Worker",
    "如果上场时己方有雷利在场，则石化自己#回合": "If Rayleigh is on the team at the start, petrifies itself for # "
                                                 "turn(s)",
    "宝石经验": "Gem EXP",
    "对所有目睹其姿色美貌者均能发动果实效果，有概率夺取对方行动能力":
        "Works on everyone who sees her beauty, with a chance to leave them unable to act",
    "寻宝达人": "Treasure Hunter",
    "尤娜） 、暗夜礼服(哥特时代,玄色风暴,荣光华服,乌衣秀色,雾色之歌,丝缎流光)、新年礼服(魔幻时空,重羽貂裘,光耀华服,锦绣玫香,火焰荣装,明舒春色)、七武海时装(仁侠鲸鲨,锐之鹰眼,暗蝠之翼,红心罗纹,沙丘毒鳄,芳甜九蛇)、夏日清凉时装(时光印记,海风Liệt nhật,蓝调乐章,激热舞步,盛夏狂潮,虹霓新雨)中选择获得#件":  # noqa: E501
        "Yuna), the Night Gowns (Gothic Age, Dark Storm, Glorious Gown, Black Silk, Mist Song, Silken Gleam), the New "
        "Year Gowns (Magic Time, Feather Fur, Radiant Gown, Rose Brocade, Flame Glory, Bright Spring), the Warlord "
        "outfits (Chivalrous Whale Shark, Hawk Eyes, Bat Wings, Red Heart, Dune Crocodile, Sweet Kuja) and the "
        "Summer outfits (Time Mark, Sea Breeze, Blues, Hot Dance, Summer Wave, Rainbow Rain): choose #",
    "尤斯塔斯基德": "Eustass Kid",
    "属性宝钻": "Attribute Diamond",
    "巨蓝鲛·自由果实": "Great Blue Shark·Freedom Fruit",
    "当使用得当时，堪称天台娇子": "Used well, it makes its owner the darling of the skies",
    "当目标血量小于总血量#%时，对目标造成当前总血量伤害":
        "When the target's HP is below #% of its max, deals damage equal to its current HP",
    "当目标血量小于总血量#%时，对目标造成当前总血量伤害（果实每升一级提高#%血量判断上限）":
        "When the target's HP is below #% of its max, deals damage equal to its current HP (each fruit level "
        "raises the threshold by #%)",
    "彩虹·猫猫果实": "Rainbow·Cat-Cat Fruit",
    "必杀攻击 + #%": "Lethal ATK +#%",
    "必杀攻击+#%": "Lethal ATK +#%",
    "怒气攻击免伤": "Rage attack damage reduction",
    "怒气攻击免伤 + #%": "Rage attack damage reduction +#%",
    "怒气攻击免伤 +#%": "Rage attack damage reduction +#%",
    "怒气攻击时如果当目标处于毒状态时,附加#%魔法攻击伤害，无视魔法防御":
        "Rage attacks on a poisoned target deal #% Magic ATK extra damage, ignoring Magic DEF",
    "怒气攻击时如果目标处于灼烧状态时,附加#%必杀攻击伤害，无视必杀防御":
        "Rage attacks on a burning target deal #% Lethal ATK extra damage, ignoring Lethal DEF",
    "怒气攻击时如果目标怒气大于等于#时，对其造成#%伤害可以回复自身生命":
        "Rage attacks on a target with # Rage or more heal the attacker by #% of the damage dealt",
    "怒气攻击时有#%概率提升自身#%所有伤害，效果持续#回合":
        "Rage attacks have a #% chance to raise all own damage by #% for # turn(s)",
    "怒气攻击时，每击杀#个敌人，则回复自身#怒气": "Rage attacks: for every # enemies killed, regains # Rage",
    "怒气攻击有概率直接秒杀目标": "Rage attacks have a chance to kill the target outright",
    "怒气攻击附加#次额外攻击，对敌方怒气最高伙伴造成伤害，如果目标怒气值小于等于#，则石化#回合":
        "Rage attacks add # extra hit(s) on the enemy with the most Rage; if its Rage is # or less, it is petrified "
        "for # turn(s)",
    "我是测试果实#": "I am test fruit #",
    "我是测试果实#，#级上限": "I am test fruit #, max Lv.#",
    "我是等级#描述": "Level # description",
    "所有攻击#%石化目标#回合": "Every attack has a #% chance to petrify the target for # turn(s)",
    "所有攻击#%降低目标#怒气": "Every attack has a #% chance to lower the target's Rage by #",
    "拥有随意产生出灵体能力，如被灵体穿过身体话，能令人内心变得极为消沉":
        "Summons ghosts at will; anyone a ghost passes through falls into deep despair",
    "据得到它人说，这件衣服是从天空掉下来，无论是材料还是制作工艺都是个迷":
        "Those who found it say it fell from the sky; both its cloth and its making are a mystery",
    "据称得到他人说，这件斗篷是从天空掉下来，而那个地方，有人称之为空岛":
        "Those who found it say this cloak fell from the sky, from a place some call Skypiea",
    "据说这是空岛上居民用来往返于白海与青海之间便携交通工具，被青海人视作珍宝":
        "Said to be what Skypieans use to travel between the White Sea and the Blue Sea; Blue Sea folk treasure it",
    "排行榜猎手": "Ranking Hunter",
    "提升生命上限": "Raises max HP",
    "攻击时有概率使目标物理攻击降为#，效果持续#回合":
        "Attacks have a chance to lower the target's Phys ATK to # for # turn(s)",
    "攻击时有概率攻击敌方全体": "Attacks have a chance to hit every enemy",
    "攻击时选择敌方随机二人，每人有#%概率附加混乱状态，持续#回合（混乱状态下目标随机攻击一个目标）":
        "Attacks two random enemies, each with a #% chance to be confused for # turn(s) (a confused crewmate "
        "attacks a random target)",
    "放逐：暂时离场，无法攻击也无法被攻击到": "Banished: out of the battle for a while, unable to attack or be "
                                             "attacked",
    "斯考尔": "Skoll",
    "新春矿石选择包": "New Year Ore Choice Pack",
    "新春超值选择包": "New Year Value Choice Pack",
    "新春超值选择包，使用后可定向从转职卡、高级精灵魔粉*#中选择一件":
        "New Year Value Choice Pack: use to choose one of a Job Change Card or Advanced Spirit Powder x#",
    "无效果": "No effect",
    "旦旦快乐": "Happy New Year",
    "时装": "Fashion",
    "时装选择包": "Fashion Choice Pack",
    "星灵之链+#": "Star Spirit Chain +#",
    "星灵之链+#碎片": "Star Spirit Chain +# Fragment",
    "星灵之链碎片": "Star Spirit Chain Fragment",
    "星灵刻冠+#": "Star Spirit Crown +#",
    "星灵刻冠+#碎片": "Star Spirit Crown +# Fragment",
    "星灵刻冠碎片": "Star Spirit Crown Fragment",
    "星灵幕布+#": "Star Spirit Mantle +#",
    "星灵幕布+#碎片": "Star Spirit Mantle +# Fragment",
    "星灵幕布碎片": "Star Spirit Mantle Fragment",
    "星灵指戒+#": "Star Spirit Ring +#",
    "星灵指戒+#碎片": "Star Spirit Ring +# Fragment",
    "星灵指戒碎片": "Star Spirit Ring Fragment",
    "星灵指挥杖+#": "Star Spirit Baton +#",
    "星灵指挥杖+#碎片": "Star Spirit Baton +# Fragment",
    "星灵指挥杖碎片": "Star Spirit Baton Fragment",
    "星灵狙杀枪+#": "Star Spirit Sniper Rifle +#",
    "星灵狙杀枪+#碎片": "Star Spirit Sniper Rifle +# Fragment",
    "星灵狙杀枪碎片": "Star Spirit Sniper Rifle Fragment",
    "星灵金甲+#": "Star Spirit Gold Armor +#",
    "星灵金甲+#碎片": "Star Spirit Gold Armor +# Fragment",
    "星灵金甲碎片": "Star Spirit Gold Armor Fragment",
    "是一名个性十分残暴海贼": "A pirate of extremely brutal nature",
    "普攻怒攻增加毒效果果实#": "Fruit #: normal and rage attacks poison",
    "普攻技能伤害加深": "More damage from normal attack skills",
    "普通和怒气攻击时，当目标血量小于总血量#%时，对目标造成当前总血量伤害":
        "Normal and rage attacks on a target below #% of its max HP deal damage equal to its current HP",
    "普通攻击#%概率为自己回复血量(治疗率与必攻相关）":
        "Normal attacks have a #% chance to heal itself (healing scales with Lethal ATK)",
    "普通攻击#%概率为自己回复血量(治疗率与魔攻相关）":
        "Normal attacks have a #% chance to heal itself (healing scales with Magic ATK)",
    "普通攻击使目标永久石化": "Normal attacks petrify the target for good",
    "普通攻击免伤 + #%": "Normal attack damage reduction +#%",
    "普通攻击后使攻击者永久放逐": "After a normal attack, the attacker is banished for good",
    "普通攻击后使目标永久冰冻": "After a normal attack, the target is frozen for good",
    "普通攻击后使被攻击者永久放逐": "After a normal attack, the target is banished for good",
    "普通攻击后清楚目标身上石化效果": "After a normal attack, removes Petrify from the target",
    "普通攻击和怒气攻击时，对怒气小于等于#目标伤害增加#%":
        "Normal and rage attacks deal #2% more damage to targets with #1 Rage or less".replace("#2", "{1}")
        .replace("#1", "{0}"),
    "普通攻击和怒气攻击时，有#%概率给己方全体施加守护效果,降低受到所有伤害，持续#回合":
        "Normal and rage attacks have a #% chance to give the whole crew a Guard that lowers all damage taken, "
        "for # turn(s)",
    "普通攻击和怒气攻击都有#%概率使目标中毒#回合，毒伤害与魔法攻击有关（#级伤害）":
        "Normal and rage attacks have a #% chance to poison the target for # turn(s); poison damage scales with "
        "Magic ATK (Lv.# damage)",
    "普通攻击有#%概率石化目标#回合，将#%伤害值转化为自身血量":
        "Normal attacks have a #% chance to petrify the target for # turn(s) and turn #% of the damage into HP",
    "普通攻击有#%概率给目标附加沮丧状态，每回合降低#点怒气，持续#回合":
        "Normal attacks have a #% chance to depress the target: -# Rage each turn for # turn(s)",
    "普通攻击有概率使目标魅惑#回合": "Normal attacks have a chance to charm the target for # turn(s)",
    "暮光之钻": "Twilight Diamond",
    "最终伤害 + #%": "Final damage +#%",
    "最终幻想系列时装（": "Final Fantasy outfits (",
    "有概率冰冻目标": "Has a chance to freeze the target",
    "未装备属性：物攻+#，必攻+#，魔攻+#，物防+#，必防+#，魔防+#，生命+#）": "Unequipped: " + _STATS7 + ")",
    "未装备属性：物攻+#，必攻+#，魔攻+#，生命+#）": "Unequipped: Phys ATK +#, Lethal ATK +#, Magic ATK +#, HP +#)",
    "未装备属性：物防+#，必防+#，魔防+#，生命+#）": "Unequipped: Phys DEF +#, Lethal DEF +#, Magic DEF +#, HP +#)",
    "杀死目标后回复#%自身最大血量生命值": "After killing a target, heals #% of own max HP",
    "果实能力者可凭着意念，借助媒介使特定目标人物身上着装发生改变":
        "The user can change what a chosen person is wearing at will, through a medium",
    "果实能力者，能吸引铁制物品，也能进行反射": "The user attracts iron objects and can also repel them",
    "格斗冠军": "Fighting Champion",
    "桃笑春风": "Peach Blossom Breeze",
    "桃笑春风，意满宅园": "Peach Blossom Breeze, a happy home",
    "模拟·漩涡果实": "Mimic·Vortex Fruit",
    "模拟·狮鹫果实": "Mimic·Griffin Fruit",
    "欢乐圣诞": "Merry Christmas",
    "欢喜双蛋": "Double Holiday Joy",
    "武器果实": "Weapon Fruit",
    "每升一级增加必杀攻击#%\\n每升一级增加必杀攻击#": "Each level: Lethal ATK +#%&#13;Each level: Lethal ATK +#",
    "每升一级增加必杀防御#%\\n每升一级增加必杀防御#": "Each level: Lethal DEF +#%&#13;Each level: Lethal DEF +#",
    "每升一级增加物理攻击#%\\n每升一级增加物理攻击#": "Each level: Phys ATK +#%&#13;Each level: Phys ATK +#",
    "每升一级增加物理防御#%\\n每升一级增加物理防御#": "Each level: Phys DEF +#%&#13;Each level: Phys DEF +#",
    "每升一级增加生命#%\\n每升一级增加生命#": "Each level: HP +#%&#13;Each level: HP +#",
    "每升一级增加雷水火#属性": "Each level: Thunder, Water and Fire +#",
    "每升一级增加魔法攻击#%\\n每升一级增加魔法攻击#": "Each level: Magic ATK +#%&#13;Each level: Magic ATK +#",
    "每升一级增加魔法防御#%\\n每升一级增加魔法防御#": "Each level: Magic DEF +#%&#13;Each level: Magic DEF +#",
    "每升一级增加必杀攻击#%": "Each level: Lethal ATK +#%",
    "每升一级增加必杀攻击#": "Each level: Lethal ATK +#",
    "每升一级增加必杀防御#%": "Each level: Lethal DEF +#%",
    "每升一级增加必杀防御#": "Each level: Lethal DEF +#",
    "每升一级增加物理攻击#%": "Each level: Phys ATK +#%",
    "每升一级增加物理攻击#": "Each level: Phys ATK +#",
    "每升一级增加物理防御#%": "Each level: Phys DEF +#%",
    "每升一级增加物理防御#": "Each level: Phys DEF +#",
    "每升一级增加生命#%": "Each level: HP +#%",
    "每升一级增加生命#": "Each level: HP +#",
    "每升一级增加魔法攻击#%": "Each level: Magic ATK +#%",
    "每升一级增加魔法攻击#": "Each level: Magic ATK +#",
    "每升一级增加魔法防御#%": "Each level: Magic DEF +#%",
    "每升一级增加魔法防御#": "Each level: Magic DEF +#",
    "每当空岛陷入危机时刻，就会有一名勇士戴着这枚戒指出现":
        "Whenever Skypiea is in danger, a warrior wearing this ring appears",
    "每次普通攻击、怒气攻击以及格挡后给自己和己方扣血最多伙伴附加排斥状态，排斥状态下反弹#%受到普通攻击伤害，生效#回合":
        "After every normal attack, rage attack or block, gives itself and the most wounded crewmate Repel: "
        "reflects #% of normal attack damage taken, for # turn(s)",
    "每次被攻击且伤害大于#时，提升自身#%伤害减免效果（可叠加#次），同时给攻击者附加一个复仇标记，果实拥有者对其造成伤害提升#%，伤害提升效果不可叠加":  # noqa: E501
        "Each hit taken over # damage raises own damage reduction by #% (stacks # times) and marks the attacker for "
        "vengeance: the fruit's owner deals #% more damage to it (does not stack)",
    "毒毒果实": "Venom-Venom Fruit",
    "毒液会麻痹对手神经，使其承受生不如死痛苦": "The venom numbs the enemy's nerves and causes unbearable pain",
    "水晶粉尘原料，当佩饰涂上水晶粉尘后将会出现外层包浆，包浆自带炫彩效果，同时强化佩饰属性":
        "Raw crystal dust: an accessory coated with it gains a shining glaze that also strengthens its stats",
    "泰达": "Taida",
    "测试免疫降怒": "Test: immune to Rage loss",
    "测试免疫降怒#级，永久免疫降怒": "Test: immune to Rage loss Lv.#, immune to Rage loss for good",
    "测试果实#": "Test Fruit #",
    "测试果实(浩然专用）": "Test Fruit (developer only)",
    "测试毒": "Test Poison",
    "海王指引": "Sea King's Guidance",
    "海鸣": "Sea Roar",
    "混沌心钻": "Chaos Heart Diamond",
    "温泉·真空果实": "Hot Spring·Vacuum Fruit",
    "满满果实经验": "A Lot of Fruit EXP",
    "漩涡·黑洞果实": "Vortex·Black Hole Fruit",
    "灵灵果实": "Hollow-Hollow Fruit",
    "物攻+#%，必攻+#%，魔攻+#%，生命+#%": "Phys ATK +#%, Lethal ATK +#%, Magic ATK +#%, HP +#%",
    "物理攻击 + #%": "Phys ATK +#%",
    "物理攻击+#，必杀攻击+#，魔法攻击+#，物理防御+#，必杀防御+#，魔法防御+#，生命+#": _STATS7,
    "特制幽灵能造成强大冲击波": "Special ghosts that make powerful shock waves",
    "狂暴莫利亚": "Berserk Moria",
    "猛兽使": "Beast Master",
    "猫猫·停止果实": "Cat-Cat·Stop Fruit",
    "猫猫测试果实#]我是测试果实#，#级上限": "Cat-Cat Test Fruit #] I am test fruit #, max Lv.#",
    "献上一份心意，献上一份快乐~（装备属性：力量+#，敏捷+#，智力+#，生命+#%，生命+#":
        "A token of love and joy~ (Equipped: Strength +#, Agility +#, Intellect +#, HP +#%, HP +#)",
    "猴年时装选择包A": "Year of the Monkey Fashion Choice Pack A",
    "猴年超值果实选择包": "Year of the Monkey Fruit Choice Pack",
    "猴年超值果实选择包，使用后可以从自由果实、模拟果实、雄鹰果实、复仇果实、三叶虫果实中选择获得一种":
        "Year of the Monkey Fruit Choice Pack: use to choose one of the Freedom, Mimic, Eagle, Vengeance or "
        "Trilobite Fruit",
    "猴年超值选择包A": "Year of the Monkey Value Pack A",
    "猴年超值选择包A，使用后可以定向从乔巴钻探机、莱斯丽、罗纳露、完美暗金石*#中选择一件":
        "Year of the Monkey Value Pack A: use to choose one of the Chopper Drill, Leslie, Ronaru or Perfect Dark "
        "Gold Stone x#",
    "猴年超值选择包（中）": "Year of the Monkey Value Pack (M)",
    "猴年超值选择包（中），使用后可以从乔巴吊车碎片*#、霍艾碎片*#、芬里尔狼碎片*#、#点公会阅历*#中选择获得一种":
        "Year of the Monkey Value Pack (M): " + _CHOICE_3 + ", # guild experience x#",
    "猴年超值选择包（大）": "Year of the Monkey Value Pack (L)",
    "猴年超值选择包（大），使用后可以从乔巴吊车碎片*#、霍艾碎片*#、芬里尔狼碎片*#、#元素能量*#中选择获得一种":
        "Year of the Monkey Value Pack (L): " + _CHOICE_3 + ", # element energy x#",
    "猴年超值选择包（小）": "Year of the Monkey Value Pack (S)",
    "猴年超值选择包（小），使用后可以从乔巴吊车碎片*#、霍艾碎片*#、芬里尔狼碎片*#、果实精华*#中选择获得一种":
        "Year of the Monkey Value Pack (S): " + _CHOICE_3 + ", Fruit Essence x#",
    "猴猴·停止果实": "Monkey-Monkey·Stop Fruit",
    "猴猴·彩虹果实": "Monkey-Monkey·Rainbow Fruit",
    "猴猴·知识果实": "Monkey-Monkey·Knowledge Fruit",
    "獾獾·昆虫果实": "Badger-Badger·Insect Fruit",
    "琥珀·昆虫果实": "Amber·Insect Fruit",
    "甚至用斥力让地表一部分浮起，间接性让踩踏在飘浮着地表上自身于空中飞翔":
        "It can even lift part of the ground with repulsion and fly by standing on the floating ground",
    "甜甜果实": "Sweet-Sweet Fruit",
    "甜美情人": "Sweet Valentine",
    "生命+#%，物攻+#%，必攻+#%，魔攻+#%": "HP +#%, Phys ATK +#%, Lethal ATK +#%, Magic ATK +#%",
    "瘟疫·模拟果实": "Plague·Mimic Fruit",
    "盾牌·泰坦果实": "Shield·Titan Fruit",
    "盾牌·雄鹰果实": "Shield·Eagle Fruit",
    "睿智心钻": "Wisdom Heart Diamond",
    "知识·彩虹果实": "Knowledge·Rainbow Fruit",
    "破域之钻": "Realm Breaker Diamond",
    "破钻": "Breaker Diamond",
    "磁铁果实": "Magnet Fruit",
    "空岛居民使用法杖，被青海人视作珍宝": "A staff the Skypieans use; Blue Sea folk treasure it",
    "粉色比号": "Pink Bee",
    "系列时装（新星霜炽,冰雷铜音,空雪光子,白狩鸣曲,圣白银星,红叶械姬）、翼の羁绊礼服(樱之花雨,炼之狂潮,空之闪灵,霞之音色,骸之序章,光之奇迹)、校服时装（不良组-童梦番长,不良组-刀皇番长,不良组-青鸟番长,不良组-剑姬番长,不良组-铳枪番长,不良组-白羽番长）中选择获得#件":  # noqa: E501
        "outfits (Nova Frost, Ice Thunder, Sky Snow, White Hunt, Holy Silver Star, Red Leaf Mech), the Bond of Wings "
        "gowns (Cherry Rain, Forged Tide, Sky Spirit, Rose Sound, Bone Prelude, Miracle of Light) and the School "
        "uniforms (Delinquent Dream, Blade King, Blue Bird, Sword Lady, Gunner, White Feather): choose #",
    "系列时装（桃笑春风）": "outfit series (Peach Blossom Breeze)",
    "系列，圣诞特别呈献": "series, a Christmas special",
    "红叶械姬": "Red Leaf Mech Princess",
    "红帽子老人": "Old Man in a Red Hat",
    "绝对防御": "Absolute Defense",
    "而能力者力量、食量、攻击力皆不会改变": "while the user's strength, appetite and attack stay the same",
    "能将金属物品磁铁化，并利用磁力吸引到自身周围，作为武器或防具使用，还能把吸引来金属物以磁性斥力弹开":
        "Magnetizes metal objects and pulls them close to use as weapons or armor, and can push them away again "
        "with magnetic repulsion",
    "能粉碎一切，甚至引发海啸，在为数众多超人系恶魔果实中被誉为是最强":
        "Shatters anything and can even cause tsunamis; called the strongest of all Paramecia devil fruits",
    "自由·模拟果实": "Freedom·Mimic Fruit",
    "自由·火箭果实": "Freedom·Rocket Fruit",
    "自由·狮鹫果实": "Freedom·Griffin Fruit",
    "自由·黑洞果实": "Freedom·Black Hole Fruit",
    "自由果实": "Freedom Fruit",
    "自身每减少#%生命，受到所有伤害减少#%": "For every #% of HP lost, all damage taken is reduced by #%",
    "花精·巨蓝鲛果实": "Flower Spirit·Great Blue Shark Fruit",
    "荆棘之森，钢铁之心血姬魔女，魔魅歌声回响禁忌之地":
        "Forest of thorns, blood witch with a heart of steel, whose bewitching song echoes in the forbidden land",
    "虚空之钻": "Void Diamond",
    "行动后，对敌方血量最少目标造成伤害，伤害量和自身魔攻有关":
        "After acting, damages the enemy with the least HP (scales with own Magic ATK)",
    "行动后，给己方血量最少伙伴回复一定生命，回复值与自身魔攻有关":
        "After acting, heals the crewmate with the least HP (scales with own Magic ATK)",
    "被治疗率 + #%": "Healing received +#%",
    "装备之一，青龙": "one of the equipment set, Azure Dragon",
    "視手下為兒子，手下稱之為老爹，有個小嗜好就是喜歡喝各地名酒":
        "He treats his crew as his sons and they call him Pops; his little pleasure is fine wine from everywhere",
    "豪华矿石选择包A": "Deluxe Ore Choice Pack A",
    "豪华矿石选择包A，使用后可定向选择#铁矿、#银矿或#金矿":
        "Deluxe Ore Choice Pack A: use to choose # Iron Ore, # Silver Ore or # Gold Ore",
    "豪华矿石选择包B": "Deluxe Ore Choice Pack B",
    "豪华矿石选择包B，使用后可定向选择#铁矿、#银矿或#金矿":
        "Deluxe Ore Choice Pack B: use to choose # Iron Ore, # Silver Ore or # Gold Ore",
    "豪华矿石选择包，使用后可定向选择#铁矿、#银矿或#金矿":
        "Deluxe Ore Choice Pack: use to choose # Iron Ore, # Silver Ore or # Gold Ore",
    "赤鬼": "Red Ogre",
    "超人系恶魔果实": "Paramecia devil fruit",
    "超值坐骑包B": "Value Mount Pack B",
    "超值坐骑包B，使用后可以定向从卡鲁鸭、闪电鸭、机械鸭、钢铁鸭、智慧鸭、武装海马中选择一件":
        "Value Mount Pack B: use to choose one of Karoo, Lightning Duck, Mech Duck, Steel Duck, Wise Duck or "
        "Armored Seahorse",
    "超值果实选择包": "Value Fruit Choice Pack",
    "超值果实选择包，使用后可以从自由果实、模拟果实、雄鹰果实、复仇果实中选择获得一种":
        "Value Fruit Choice Pack: use to choose one of the Freedom, Mimic, Eagle or Vengeance Fruit",
    "超值精灵选择包": "Value Spirit Choice Pack",
    "超值精灵选择包，使用后可定向从爱斯莉丝、高级精灵魔粉*#中选择一件":
        "Value Spirit Choice Pack: use to choose one of Aslis or Advanced Spirit Powder x#",
    "路飞船长": "Captain Luffy",
    "身体可以抵挡绝大多数物理攻击，不怕子弹，对雷电攻击具绝缘性，普通攻击有#%概率回复怒气#点，每次攻击后，怒气伤害提升#%，该效果最多叠加#次":  # noqa: E501
        "The body withstands most physical attacks, shrugs off bullets and is insulated against lightning; normal "
        "attacks have a #% chance to regain # Rage, and each attack raises rage damage by #% (stacks up to # times)",
    "身体拥有绝对自由控制权，自身控制身体运动，并以不为人知方式回绝他人控制":
        "Total freedom over one's own body: it moves only at the user's will and rejects any outside control",
    "这条天使项链工艺来自于巨人族，代表着对力量无上崇拜":
        "This angel necklace was crafted by giants and stands for their worship of strength",
    "迷你果实": "Mini-Mini Fruit",
    "选择坐骑包": "Mount Choice Pack",
    "选择坐骑包，使用后可以定向从梅里摩托艇、飞鱼、精灵海豚、智慧鸭、红兽中选择一件":
        "Mount Choice Pack: use to choose one of the Merry Speedboat, Flying Fish, Spirit Dolphin, Wise Duck or Red "
        "Beast",
    "金猴果实": "Golden Monkey Fruit",
    "长刃·飞马果实": "Long Blade·Pegasus Fruit",
    "阿普在场时，己方全体伙伴每回合额外回复#点怒气": "While Apoo is in battle, the whole crew regains # more Rage each "
                                                   "turn",
    "雄鹰·巨蓝鲛果实": "Eagle·Great Blue Shark Fruit",
    "雄鹰·火箭果实": "Eagle·Rocket Fruit",
    "雄鹰·雪怪果实": "Eagle·Yeti Fruit",
    "集齐#个星灵之链+#碎片可以合成Lv#星灵之链+#": "Collect # Star Spirit Chain +# Fragments to make a Lv.# Star "
                                               "Spirit Chain +#",
    "集齐#个星灵之链碎片可以合成Lv#星灵之链": "Collect # Star Spirit Chain Fragments to make a Lv.# Star Spirit Chain",
    "集齐#个星灵刻冠+#碎片可以合成Lv#星灵刻冠+#": "Collect # Star Spirit Crown +# Fragments to make a Lv.# Star "
                                               "Spirit Crown +#",
    "集齐#个星灵刻冠碎片可以合成Lv#星灵刻冠": "Collect # Star Spirit Crown Fragments to make a Lv.# Star Spirit Crown",
    "集齐#个星灵幕布+#碎片可以合成Lv#星灵幕布+#": "Collect # Star Spirit Mantle +# Fragments to make a Lv.# Star "
                                               "Spirit Mantle +#",
    "集齐#个星灵幕布碎片可以合成Lv#星灵幕布": "Collect # Star Spirit Mantle Fragments to make a Lv.# Star Spirit "
                                           "Mantle",
    "集齐#个星灵指戒+#碎片可以合成Lv#星灵指戒+#": "Collect # Star Spirit Ring +# Fragments to make a Lv.# Star "
                                               "Spirit Ring +#",
    "集齐#个星灵指戒碎片可以合成Lv#星灵指戒": "Collect # Star Spirit Ring Fragments to make a Lv.# Star Spirit Ring",
    "集齐#个星灵指挥杖+#碎片可以合成Lv#星灵指挥杖+#": "Collect # Star Spirit Baton +# Fragments to make a Lv.# "
                                                   "Star Spirit Baton +#",
    "集齐#个星灵指挥杖碎片可以合成Lv#星灵指挥杖": "Collect # Star Spirit Baton Fragments to make a Lv.# Star Spirit "
                                               "Baton",
    "集齐#个星灵狙杀枪+#碎片可以合成Lv#星灵狙杀枪+#": "Collect # Star Spirit Sniper Rifle +# Fragments to make a "
                                                   "Lv.# Star Spirit Sniper Rifle +#",
    "集齐#个星灵狙杀枪碎片可以合成Lv#星灵狙杀枪": "Collect # Star Spirit Sniper Rifle Fragments to make a Lv.# Star "
                                               "Spirit Sniper Rifle",
    "集齐#个星灵金甲+#碎片可以合成Lv#星灵金甲+#": "Collect # Star Spirit Gold Armor +# Fragments to make a Lv.# "
                                               "Star Spirit Gold Armor +#",
    "集齐#个星灵金甲碎片可以合成Lv#星灵金甲": "Collect # Star Spirit Gold Armor Fragments to make a Lv.# Star Spirit "
                                           "Gold Armor",
    "集齐#个海王指引可以合成伙伴白星（#级可招募）":
        "Collect # Sea King's Guidance to get the crewmate Shirahoshi (recruitable at Lv.#)",
    "集齐黑连衣裙和黑长靴，你就可以得到一个黑妮可罗宾":
        "Collect the Black Dress and the Black Boots to get a Black Nico Robin",
    "雷利合成道具选择包": "Rayleigh Material Choice Pack",
    "雷利合成道具选择包，使用后可定向选择冥王信物*#、霸气宗师手册*#、伙伴招募值*#":
        "Rayleigh Material Choice Pack: use to choose Dark King's Token x#, Haki Master's Manual x# or crewmate "
        "recruit points x#",
    "雷霆": "Thunder",
    "震震果实": "Tremor-Tremor Fruit",
    "霸气值": "Haki points",
    "飞马·停止果实": "Pegasus·Stop Fruit",
    "飞马·知识果实": "Pegasus·Knowledge Fruit",
    "食用果实后成为“毒人”，呼出气体都带有毒性": 'Whoever eats it becomes a "Poison Human" whose very breath is toxic',
    "驯兽师": "Beast Tamer",
    "高级宠物选择包": "Advanced Pet Choice Pack",
    "高级宠物选择包，使用后可以定向从梅加洛、桃桃中选择一件":
        "Advanced Pet Choice Pack: use to choose Megalo or Taotao",
    "高级经验晶钻": "Advanced EXP Crystal",
    "鬼人": "Demon",
    "鬼竹": "Demon Bamboo",
    "魔化白胡子": "Demonic Whitebeard",
    "魔法攻击 + #%": "Magic ATK +#%",
    "魔犬": "Hellhound",
    "麒麟兽": "Qilin",
    "黑洞·模拟果实": "Black Hole·Mimic Fruit",
    "黑洞·雪怪果实": "Black Hole·Yeti Fruit",
    "黑连衣裙改良版": "Black Dress (Improved)",
    "黑连衣裙改良版，妮可罗宾魅惑两件套之一": "Black Dress (Improved), one of Nico Robin's two-piece charm set",
    "龙威之钻": "Dragon Might Diamond",
    "（免疫魅惑、石化状态）": "(immune to Charm and Petrify)",
    "（装备属性：力量+#，敏捷+#，智力+#，物攻+#，必攻+#，魔攻+#，生命+#":
        "(Equipped: Strength +#, Agility +#, Intellect +#, Phys ATK +#, Lethal ATK +#, Magic ATK +#, HP +#)",
    "（装备属性：力量+#，敏捷+#，智力+#，物攻+#，必攻+#，魔攻+#，生命+#%，生命+#":
        "(Equipped: Strength +#, Agility +#, Intellect +#, Phys ATK +#, Lethal ATK +#, Magic ATK +#, HP +#%, HP +#)",
    "（装备属性：力量+#，敏捷+#，智力+#，物防+#，必防+#，魔防+#，生命+#%，生命+#":
        "(Equipped: Strength +#, Agility +#, Intellect +#, Phys DEF +#, Lethal DEF +#, Magic DEF +#, HP +#%, HP +#)",
    "（装备属性：力量+#，敏捷+#，智力+#，生命+#%，生命+#": "(Equipped: Strength +#, Agility +#, Intellect +#, HP +#%, "
                                                    "HP +#)",
    "（装备属性：物攻+#，必攻+#，魔攻+#，生命+#": "(Equipped: Phys ATK +#, Lethal ATK +#, Magic ATK +#, HP +#)",
    "（设计者：昆仑nlool#）": "(designer: Kunlun nlool#)",
    "（阿普不在场或者替补出场时无效果）": "(no effect when Apoo is not in battle or comes in as a substitute)",
}

#: Whole texts replaced (the advert of the "Vô ngôn" set).
REPLACED = {"[卍-Vô Ngôn-卍]nghe nói là. . . mua game tại LouLx Game": "[Vô Ngôn] Trang bị huyền thoại."}
_DECORATION = re.compile(r"卍-?|-?卍")

#: Full-width punctuation -> ASCII (the client's own Vietnamese texts use ASCII).
_PUNCT = str.maketrans({"，": ", ", "：": ": ", "；": "; ", "！": "! ", "？": "? ", "。": ". ", "、": ", ",
                        "（": " (", "）": ")", "【": "[", "】": "]", "“": '"', "”": '"', "～": "~"})
_SENTENCE_GLUE = re.compile(r"(?<=[a-zà-ỹ])\.(?=[A-ZÀ-Ỹ][a-zà-ỹ])")
_SPACES = re.compile(r" {2,}")
_ORDINAL = re.compile(r"\b(\d+)th\b")
_BRACKET_GLUE = re.compile(r"\](?=[A-Za-zÀ-ỹ])")
_SEPARATOR = {"。": ". ", "！": "! ", "；": "; ", "？": "? ", "\\n": "&#13;"}


def _fill(template: str, numbers: list[str]) -> str:
    if "{" in template:
        return template.format(*numbers)
    parts = template.split("#")
    out = parts[0]
    for index, part in enumerate(parts[1:]):
        out += (numbers[index] if index < len(numbers) else "#") + part
    return _ORDINAL.sub(lambda m: _ordinal(int(m.group(1))), out)


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _phrase(piece: str) -> str:
    stripped = piece.strip(" ，,")
    key = NUM.sub("#", stripped)
    english = PHRASES.get(key)
    if english is None and key.startswith("【") and key.endswith("】"):  # a bracketed piece: its inside
        inner = PHRASES.get(key[1:-1])
        english = f"[{inner}]" if inner is not None else None
    if english is None:
        return piece
    lead = piece[:len(piece) - len(piece.lstrip(" ，,"))]
    return (", " if "，" in lead or "," in lead else lead) + _fill(english, NUM.findall(stripped))


def translate(text: str) -> str:
    """``text`` with its Chinese pieces in English (pieces with no translation are left as they are)."""
    if not HAN.search(text):
        return text
    out = []
    for part in SPLIT.split(text):
        if not part:
            continue
        if part in _SEPARATOR:
            out.append(_SEPARATOR[part])
        elif HAN.search(part):
            out.append(_phrase(part))
        else:
            out.append(part)
    return "".join(out)


def tidy(text: str) -> str:
    """ASCII punctuation, the client's line breaks, a space after each full stop, no doubled spaces."""
    text = text.replace("\\n", "&#13;").translate(_PUNCT)
    text = _SENTENCE_GLUE.sub(". ", text)
    text = _BRACKET_GLUE.sub("] ", text).replace(". .", ".")
    text = _SPACES.sub(" ", text)
    return text.replace(" )", ")").replace("( ", "(").replace(" ,", ",").strip()


def clean(attribute: str, text: str) -> str:
    """What the client is given for an item's text attribute."""
    if not TEXT_ATTRIBUTES.match(attribute):
        return text
    text = REPLACED.get(text, text)
    return tidy(_DECORATION.sub("", translate(text)))
