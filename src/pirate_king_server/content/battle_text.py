"""English for the battle texts the Vietnamese client left in Chinese: buffer names and descriptions (``buffer.xml``)
and a few skill texts (``skill.xml``), both in ``assets/xmls/xmls.txt``. Applied as the package is served
(``net/xml_package.py``), like the item texts (``content/item_text.py``).

The battle shows a buffer's ``des`` in a fighter's tooltip and its ``name`` in the skill and hero panels. 39 names
and 3 descriptions were left in Chinese (simplified and traditional spellings of the same status). In ``skill.xml``,
2 names, 5 upgrade tips (``skillTip``) and 11 descriptions were (part) Chinese; those descriptions are given whole
in English, keeping their Vietnamese ``[type]`` prefix like every other skill. A skill's ``class`` is a category
label: the 4 Chinese ones take the client's own Vietnamese label for the same category.

The floating "怒气↑ / 怒气↓" (rage up/down) art a buffer shows is redrawn instead (``tools/art/rage_tips.py``).
"""

from __future__ import annotations

#: buffer.xml ``name`` and ``des``.
BUFFER: dict[str, str] = {
    "伤害加深": "Vulnerable",
    "免疫": "Immune",
    "冰冻": "Frozen",
    "出血": "Bleed",
    "剧毒": "Deadly Poison",
    "反扑": "Counterattack",
    "吓破胆": "Terrified",
    "坚韧": "Tenacity",
    "守护": "Guard",
    "封印治疗": "Heal Sealed",
    "必杀腐蚀": "Lethal Corrosion",
    "必殺腐蝕": "Lethal Corrosion",
    "恐惧": "Fear",
    "控制": "Control",
    "撕裂": "Tear",
    "沮丧": "Dejected",
    "沮喪": "Dejected",
    "治疗": "Heal",
    "治療": "Heal",
    "海洋之盾": "Ocean Shield",
    "混乱": "Confusion",
    "灼烧": "Burn",
    "灼燒": "Burn",
    "爱心护盾": "Love Shield",
    "物理腐蚀": "Physical Corrosion",
    "物理腐蝕": "Physical Corrosion",
    "狂暴": "Berserk",
    "狙擊": "Snipe",
    "眩晕": "Stun",
    "石化": "Petrify",
    "破甲": "Armor Break",
    "铁壁": "Iron Wall",
    "锈刃": "Rusty Blade",
    "魅惑": "Charm",
    "魔免": "Magic Immunity",
    "魔法腐蚀": "Magic Corrosion",
    "魔法腐蝕": "Magic Corrosion",
    "麻痺": "Paralysis",
    "鼓舞": "Inspire",
}
#: buffer.xml ``des`` that differ from the name's English.
BUFFER_DES: dict[str, str] = {
    "伤害加深": "Takes more damage",
    "封印治疗": "Cannot be healed",
    "加20點怒氣": "+20 Rage",
}

#: skill.xml ``name``.
SKILL_NAME: dict[str, str] = {
    "蓝猴子敲钹": "Blue Monkey Cymbals",
    "路飞,普通技能,小弟技能,目标自己,1234,5率鼓舞25气,": "Inspire",  # a designer's note left as the name
}
#: skill.xml ``skillTip``.
SKILL_TIP: dict[str, str] = {
    "強化武器.戒指可提高技能伤害": "Upgrading the weapon and ring raises skill damage",
    "強化武器戒指魔法器可提高技能傷害": "Upgrading the weapon, ring and magic item raises skill damage",
    "强化武器可提高第一段技能伤害，强化戒指可以提高第二段技能伤害":
        "Upgrading the weapon raises the first hit's damage, upgrading the ring raises the second hit's",
    "强化武器可提高第一段技能伤害，强化魔器可以提高第二段技能伤害":
        "Upgrading the weapon raises the first hit's damage, upgrading the magic item raises the second hit's",
    "强化魔器可提高治疗量": "Upgrading the magic item raises healing",
}
#: skill.xml ``class``: the client's own label for the category.
SKILL_CLASS: dict[str, str] = {
    "怒氣攻擊": "Nộ công",
    "必殺攻擊": "Tất sát",
    "己方状态": "T.thái Phe ta",
    "魔法攻擊": "Phép",
}
#: skill.xml ``des`` (whole texts).
SKILL_DES: dict[str, str] = {
    "[Vật lý]：Gây s.thương hàng dọc địch (ko tăng nộ cho m.tiêu)，hồi cho đồng đội 25 nộ.":
        "[Vật lý]: Damages an enemy column (does not raise the targets' rage), restores 25 rage to allies.",
    "[T.sát]：使用六式之一的铁块技能，硬化拳头攻击对手。对敌方直线造成伤害，有概率使目标沉默1回合（不增加目标怒气）":
        "[T.sát]: Uses Tekkai, one of the Six Powers, striking with a hardened fist. Damages an enemy row, with a"
        " chance to silence the targets for 1 round (does not raise their rage).",
    "[T.sát]：使用六式之一的指枪技能。以硬化的手指电光火石间向敌人左右交替攻击。对敌方直线造成2次伤害，回复自身怒气35点":
        "[T.sát]: Uses Shigan, one of the Six Powers, jabbing left and right with hardened fingers in a flash."
        " Damages an enemy row twice and restores 35 rage to self.",
    "[Vật lý]：对敌方全体造成伤害，有概率使目标眩晕、沉默（不增加目标怒气）":
        "[Vật lý]: Damages all enemies, with a chance to stun and silence them (does not raise their rage).",
    "[Vật lý]：将自身变化成枪，双手扣动扳机，发射特殊子弹。Tấn công 1 kẻ địch，降低目标怒气25点":
        "[Vật lý]: Turns into a gun and pulls the trigger with both hands, firing special bullets. Attacks 1 enemy"
        " and lowers its rage by 25.",
    "[Vật lý]:四周氧气全部抽空，除自己以外的所有生物缺氧而亡。Gây sát thương cho tất cả kẻ địch, đầu độc mục tiêu"
    " trong 2 lượt và phục hồi 50 điểm giận dữ cho bản thân.":
        "[Vật lý]: Draws all the air out of the surroundings, so every creature but the user suffocates. Damages"
        " all enemies, poisons them for 2 rounds and restores 50 rage to self.",
    "[V.công, Tất sát]：Sử dụng Trái ác quỷ để phát ra sức mạnh đủ để làm rung chuyển cả biển cả, khiến tất cả kẻ"
    " thù hai lần. Lần đầu sẽ gây 200% sát thương phép thuật chí mạng vật lý. Lần thứ hai sẽ gây 100% sát thương"
    " phép thuật chí mạng vật lý. Tất cả kẻ thù sẽ giảm 25 Nộ. , và có khả năng bị choáng.艞, có 40% khả năng đốt"
    " cháy mục tiêu và hồi lại 25 điểm nộ cho bản thân. Sát thương đốt cháy có liên quan đến đòn tấn công chí mạng."
    " Phục hồi 10/100 HP của bản thân sau khi bị sát thương":
        "[V.công, Tất sát]: Uses the Devil Fruit's power to shake the whole sea, striking all enemies twice: 200%"
        " physical and lethal damage, then 100%. All enemies lose 25 rage and may be stunned; 40% chance to burn"
        " the target (burn damage scales with lethal attack) and restore 25 rage to self. Restores 10% of own HP"
        " after taking damage.",
    "[Đ.biệt]：自己": "[Đ.biệt]: Self.",
    "[Phép]：Tấn công 1 kẻ địch，极高概率混乱目标1回合":
        "[Phép]: Attacks 1 enemy, with a very high chance to confuse it for 1 round.",
    "[T.sát]：使用恶魔果实能力放出暴风雨般的强力打击，Tấn công 1 kẻ địch巨大伤害1000%，"
    "附加一次额外伤害。永久沉默目标。回复25怒气":
        "[T.sát]: Uses the Devil Fruit's power to unleash a storm of mighty blows: attacks 1 enemy for a huge"
        " 1000% damage plus one extra hit, silences it for good, and restores 25 rage.",
    "[Vật lý]：Tấn công 1 kẻ địch430%伤害。并灼褗。灼褗目标伤害与必杀有关。眩艞对方":
        "[Vật lý]: Attacks 1 enemy for 430% damage, burns it (burn damage scales with lethal attack) and stuns it.",
    "[Đ.biệt]：自己，回复100怒气": "[Đ.biệt]: Self, restores 100 rage.",
}

#: file -> tag -> attribute -> {original: English}
TABLES: dict[str, tuple[bytes, dict[str, dict[str, str]]]] = {
    "buffer.xml": (b"<buffer ", {"name": BUFFER, "des": {**BUFFER, **BUFFER_DES}}),
    "skill.xml": (b"<skill ", {"name": SKILL_NAME, "skillTip": SKILL_TIP, "class": SKILL_CLASS, "des": SKILL_DES}),
}
