"""English for the tutorial texts the Vietnamese client left in Chinese (``guide.xml`` in ``assets/xmls/xmls.txt``).
Applied as the package is served (``net/xml_package.py``), like the battle texts (``content/battle_text.py``).

``girl`` is the guide girl's tip bubble, shown when a quest is handed in (``GuideConst.doTaskGuide``) or a tutorial
step is reached; ``newhero`` / ``petegg`` the small "new crewmate" / "new pet" windows. The names are the ones the
client already uses (``heroes.xml``, the egg item 110001). The tip box is 260 x 50 px of 14 px text, so each tip
is kept to about two English lines. ``guide`` rows' ``type`` is a label the client never shows.
"""

from __future__ import annotations

#: guide.xml ``text``, ``heroName`` and ``eggName``.
GUIDE: dict[str, str] = {
    "先选中想要强化的装备，再点击 强化 按钮进行强化！":
        "Select the gear to enhance, then click Enhance!",
    "港口是大家停靠主船的地方，在港口界面可以修改你的留言":
        "The port is where main ships dock. You can edit your message here.",
    "并且通过点击其他玩家的主船查看他们的留言":
        "Click another player's main ship to read their message.",
    "在资源界面能够占领资源，占领时间结束后将会获得贝里。":
        "Occupy resource points here; when the time is up you get belly.",
    "请选择阵营，选择阵营后将可以加入公会同其他玩家一起冒险~":
        "Choose a camp, then join a guild and adventure with others~",
    "恭喜您，藏金室可以开启了，在主船界面可以进行藏金室的查看。":
        "The Gold Room can now be opened! Find it on your main ship.",
    "藏金室能够提高出航时获得金币的概率。":
        "The Gold Room raises your chance of finding gold when sailing.",
    "舱室升级会有冷却时间": "Cabin upgrades have a cooldown.",
    "宠物升级之后获得技能点数，消耗技能点数可以领悟宠物技能":
        "Pets earn skill points by levelling up; spend them on pet skills.",
    "在珍兽岛中可以训练宠物，选中宠物，点击训练就可以训练宠物啦！":
        "Train pets on the pet island: select a pet and click Train!",
    "宠物可以进行装备，装备后的宠物会显示在城镇中":
        "Pets can be equipped; an equipped pet follows you in town.",
    "汪汪...": "Woof woof...",
    "肯特": "Kent",
    "莱娜": "Lena",
    "约基": "Yorki",
    "咻咻": "Chou Chou",
}

TABLES: dict[str, tuple[bytes, dict[str, dict[str, str]]]] = {
    "guide.xml": (b"<newhero ", {"text": GUIDE, "heroName": GUIDE, "eggName": GUIDE}),
}
