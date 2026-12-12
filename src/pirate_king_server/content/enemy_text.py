# ruff: noqa: E501  (a text table: each entry is one client string)
"""Enemy texts the client's XML still has in Chinese: army lines and victory conditions (``army.xml``), three
elite copies (``elitecopy.xml``), enemy heroes' names and descriptions (``heroes.xml``, ``boatBattle_hero.xml``).

Asked for: the Vietnamese the client already has for the same character wherever it has one (``VIETNAMESE``: the
name and description of the row with the same Chinese template name in any other client file, by majority), the
client's own Vietnamese wording for the same kind of text (``PATTERNS``), and English for the rest (``ENGLISH``).
Applied to the served package by ``net/xml_package.py``; the server never sends these texts.
"""

from __future__ import annotations

VIETNAMESE: dict[str, str] = {
    '卡鲁鸭':
        'Vịt Karoo',
    '一只有爪子的鸭子，阿拉巴斯坦王国公主奈菲鲁塔丽薇薇（比比公主）的坐骑。为了保护自己的主人能够发挥出超鸭般的毅力。':
        'Một con vịt có móng vuốt,là vật nuôi của công chúa Vivi,để phòng vệ chủ nhân có thể phát huy sự kiên trì hơn hẳn những con vịt bình thường.',
    '罗布森':
        'Robson',
    '这是一种适应雪山气候的生物，不过虽然做了所谓的交通工具，可是却非常懒散，通常都是蜷起腿来慢吞吞地走路，而且头脑十分简单呢……':
        'đây là một loài động vật thích ứng được trong thời tiết có tuyết, nhưng dù đã tạo ra một cái gọi là phương tiện giao thông nhưng vẫn rất lười đi lại, thông thường sẽ quắp chân lại và lăn đi, hơn nữa, đầu óc cũng rất đơn giản.',
    '沙漠食人花':
        'Hoa ăn thịt người',
    '平时隐藏在沙漠里面，专门攻击旅行者和较小的生物。':
        'bình thường trốn trong sa mạc, chuyên tấn công người đi du lịch và các loài động vật nhỏ.',
    '沙漠大蜥蜴':
        'Thằn lằn khổng lồ',
    '巨型的蜥蜴，一般两只一起捕猎，由于体型巨大拥有尖牙和利爪所以位于阿拉巴斯坦沙漠食物链顶端。':
        'Con thằn lắn khổng lồ, bình thường thì 2 con sẽ cùng đi săn bắt, bởi vì có hàm răng to và các móng vuốt sắc nhọn nên nằm trong top đầu những động vật ăn thịt của sa mạc Alabasta.',
    '炮台':
        'Tháp pháo',
    '路西':
        'Lucy',
    '微卡':
        'Microcard',
    '“小人族，侦查队队员之一。情绪容易失控，爱哭鬼。':
        'Một hình người nhỏ, một trong những thành viên của đội trinh sát. Dễ dàng mất kiểm soát về mặt cảm xúc, hay khóc nhè.',
    '春风公主':
        'Công Chúa Gió Xuân',
    '来自海滨小镇的女孩。与从小相依为命的哥哥经营着一家冒险用品商店“海蓝之星”。一次偶然的机会，哥哥食用了偶然获得的恶魔果实被变成了玩具熊。为了找到将哥哥变回原样的方法，女孩从此踏上了冒险的道路。':
        'Một cô gái đến từ một thị trấn ven biển. Cô và anh trai, những người đã phụ thuộc vào nhau từ khi còn nhỏ, điều hành Aquamarine, một cửa hàng cung cấp đồ phiêu lưu. Tình cờ, anh trai anh ăn trái ác quỷ mà anh tình cờ có được và bị biến thành một con gấu bông. Để tìm cách đưa anh trai mình trở lại trạng thái ban đầu, cô gái dấn thân vào một cuộc phiêu lưu.',
    '可雅':
        'Kaya',
    '体弱多病的可雅小姐，唯一的朋友就是乌索普。温柔善良但是内心坚定，在得知克洛的身份之后决心振作起来不再让乌索普为自己担心。':
        'Tiểu thư Kaya, cơ thể yếu đuối, nhiều bệnh, bạn thân duy nhất là Usopp. Bề ngoài thì dịu dàng lương thiện, bên trong thì vô cùng kiên định mạnh mẽ.',
    '修佐':
        'Shuzo',
    'Z所统领的新生海军成员，曾经是海军中一名优秀的海兵，是个思想非常激进的男人。':
        'Thành viên của Thủy Đội mới do Z thống lĩnh, từng là hải binh ưu tú trong Thủy Đội, là người có tư tưởng rất tiến bộ',
    '巴法罗':
        'Buffalo',
    '超人系转转果实的能力者。可以像直升机一样在天空飞行，也可以转起暴风。是堂吉诃德海贼团的战斗员。':
        'Superman là khả năng biến trái cây. Nó có thể bay trên bầu trời như một chiếc trực thăng hoặc biến thành một cơn bão. Anh ta là một chiến binh của băng hải tặc Don Quixote.',
    '功夫海牛':
        'Bò biển Kungfu',
    '功夫的狂热爱好者，曾经成为路飞的弟子。会使用霸气。':
        'Là một người hâm mộ kung fu và từng trở thành đệ tử của Luffy. Có thể sử dụng Haki.',
    '拳击手章鱼':
        'Boxer Octopus',
    '带拳套的章鱼，是新世界中少见的海洋生物。':
        'Bạch tuộc có nắm đấm là sinh vật biển quý hiếm ở Tân Thế giới.',
    '布里德':
        'Breed',
    '宠物果实的能力者，能力是作出绿色圆环,被圆环套住的生物任由他控制。':
        'Khả năng của người sử dụng trái cây thú cưng là tạo ra một chiếc nhẫn màu xanh lá cây và sinh vật bị bắt trong chiếc nhẫn có thể được điều khiển bởi anh ta.',
    '狂化布里德':
        'Mad Breed',
    '霍迪':
        'Hordy',
    '新鱼人海贼团船长，因为服用过量的凶药造成身体产生很大变化，性情变得更为残暴。':
        'Thuyền trưởng Băng New Fishman, cực đoan và máu lạnh vô tình, không từ thủ đoạn để đạt mục đích. Là người đàn ông lớn lên trong sự thù hận và phẫn nộ của Tộc người cá.',
    '阿普':
        'Apoo',
    '广播海贼团船长，是一个很喜欢音乐，也很自恋的男人。':
        'Thuyền trưởng băng On air, xuất thân Grandline, 1 trong 11 siêu tân tinh, tiền thưởng 198 triệu beri, xếp thứ 6. Tộc tay dài, mặc kiểu Trung Quốc. Sở hữu trái ác quỷ có thể dùng sóng âm là nổ tung người.',
    '丽丽':
        'Lily',
    '巨人族少女，恶魔果实能力者，绰号是暴食女丽丽！':
        'Thiếu nữ tộc người khổng lồ, có năng lực của ác ma quả thực, tên lily',
    '藤虎':
        'Fujitora',
    '盲眼剑客、海军本部新大将。原为无人知晓的民间高手，战力相当强大，被称为实力超强的怪物。':
        'Một kiếm sĩ mù và đô đốc mới của Bộ chỉ huy Hải quân. Anh ta vốn là một cao thủ dân gian vô danh với sức chiến đấu đáng kể và được biết đến như một con quái vật siêu mạnh.',
    '堂吉诃德家族成员':
        'Thành viên Don Quixote',
    '堂吉诃德家族成员之一，名字未知，常在赌场游荡。':
        'Là thành viên của gia đình Don Quixote, không rõ tên tuổi và thường lui tới các sòng bạc.',
    '小人族，侦查队队员之一。情绪容易失控，爱哭鬼。':
        'Một hình người nhỏ, một trong những thành viên của đội trinh sát. Dễ dàng mất kiểm soát về mặt cảm xúc, hay khóc nhè.',
    '木偶士兵':
        'Mộc ngẫu sĩ binh',
    '音乐型扯线木偶，常常敲打鼓来表现节奏感。':
        'Rối dây nhạc thường đánh trống để thể hiện nhịp điệu.',
    '愤怒雷兵':
        'Phẫn nộ lôi binh',
    '独脚的玩具士兵，就算单脚平衡感也十分好，它好像拥有着“不为人知”的身份。':
        'Người lính đồ chơi một chân có khả năng giữ thăng bằng rất tốt dù chỉ bằng một chân, dường như không rõ danh tính.',
    '斯巴达恩':
        'Spartan',
    '斗牛角斗场剑斗士，获得月大会冠军51次，竞技场的明星剑斗士之一。':
        'Một võ sĩ đấu kiếm ở đấu trường đấu bò đã giành được 51 chức vô địch hàng tháng và là một trong những võ sĩ kiếm ngôi sao trên đấu trường.',
    '路飞在隐藏自己时使用的身份，发音与“路飞”很像。“路西”这名字是在被弗兰奇拳打后脑勺后想出来的名字。':
        'Danh tính mà Luffy sử dụng để che giấu bản thân được phát âm giống như Luffy. Cái tên Lucie xuất hiện sau khi bị Frenchy đấm vào sau đầu.',
    '佩罗娜':
        'Perona',
    '在西凯亚鲁王国遗址与索隆一同成长的2年间，从任性少女成长为哥特系大美人。服装上也从原来的小短裙换成哥特味十足的百褶长裙。':
        'Dung mạo của 1 cô công chúa đáng yêu, nhưng tính cách lại giống con trai, đặc điểm là đầu đội vương miện, tóc màu hồng cột đuôi ngựa, tiếng cười độc đáo Oh la oh la oh la. Có sức mạnh của Trái Linh linh, người quỷ, có thể tùy ý sinh ra linh thể. Nếu như bị linh thể đâm vào, thì tâm trạng trở nên hết sức chán nản, u linh đặc biệt có thể tạo ra sóng xung kích mạnh.',
    '豹人马':
        'Leopard Centaur',
    '下半身是豹的身体，与巨大龙一样是幻想中的生物，其本质是人类，只是下半身被换成了动物的腿。':
        'Nửa phần cơ thể là báo, là sinh vật viển tưởng như rồng, bản chất là người, chỉ là nửa phần dưới bị đổi thành chân động vật',
    '哈蒙德':
        'Hammond',
    '新鱼人海贼团战斗员，穿着打扮像流氓，特征是微翘的卷发，下巴有一小撮胡子。十分轻视人类，把人类当成工具一样使用。':
        'Thành viên Băng New Fishman, ăn mặc như lưu manh, đặc trưng là mái tóc xoăn hơi vểnh lên, dưới cằm có chòm râu. Rất khinh thường con người, coi con người như công cụ để sử dụng.',
    '茶胡子':
        'Brownbeard',
    '身材肥大，把长长的茶色胡子扎成三条辨子。曾经是新世界里有名的海贼，却因输给霍金斯而被瓦解了海贼团。':
        'Thân hình to béo, râu nâu dài buộc thành 3 túm. Từng là hải tặc nổi tiếng trong Tân Thế Giới, nhưng vì thua Hawkins mà bị giải tán Băng Hải tặc.',
    '绿速龙':
        'Rồng xanh',
    '由凯撒研发的人工生命体，性情非常残暴，不好控制。':
        'Thể sinh mệnh nhân tạo do Caesar tạo ra, tính tình vô cùng tàn bạo, không dễ khống chế.',
    '史莱姆':
        'Slime',
    'H2S在岛上制造大规模杀戮武器。凯撒将侵袭庞克哈萨德的H2S毒气经过压缩，制造成了如今的毒气怪物“史莱姆”又叫做“死亡国度”。':
        'H2S tạo ra vũ khí tàn sát quy mô lớn trên đảo. Caesar đã nén ép khí độc H2S đã xâm nhập Punk Hazard, tạo ra quái vật khí độc “Slime”, còn có tên gọi là “Dead Nation”.',
    '维尔戈':
        'Vergo',
    '海军中将，新世界里海军支部G-5基地长。以竹子作为武器，脸上总是黏着吃剩的食物残渣。暗地里却还有另一个身份……':
        'Trung tướng Thủy Đội, trưởng căn cứ G-5 chi bộ Thủy Đội Tân TG. Lấy tre làm vũ khí, trên mặt luôn dính thức ăn thừa. Hắn còn có một thân phận khác ít người biết…',
    '莫奈':
        'Monet',
    '表面上是凯撒的秘书，实际上却是王下七武海之一多弗郎明哥的手下。是个拥有曼妙身材的绿发美女，雪雪果实能力者。':
        'Bề ngoài là thư ký của Caesar, nhưng thật ra là thuộc hạ của Doflamingo. Là cô gái xinh đẹp với mái tóc xanh lục, là người có sức mạnh của Trái Yuki Yuki.',
    '万年雪·莫奈':
        'Vạn niên tuyết·Monet',
    '雪雪果实能力者，使用雪雪果实的效果另自己转换为雪的体质。':
        'Người có sức mạnh của Trái Yuki Yuki, sử dụng hiệu quả của Trái Yuki Yuki để chuyển đổi bản thân thành thể chất tuyết.',
    '凯撒':
        'Caesar',
    '原属于海军“科学部队”成员之一，贝加庞克的原同僚。因为思想极端偏激，并处处与贝加庞克作对，曾一度被逮捕，之后却成功从监狱船中脱逃。后来成为通缉犯的疯狂科学家，悬赏金额高达三亿贝里。':
        'Vốn là một thành viên của “Đội khoa học” Thủy Đội，đồng liêu của Vegapunk. Nhưng do tư tưởng cực đoan và nhiều lần chống đối Vegapunk, nên đã từng bị bắt và sau đó đã thành công thoát khỏi nhà tù trên tàu. Sau này trở thành tội phạm bị truy nã với số tiền thưởng lên tới 300 triệu beri.',
    '死国凯撒':
        'Dead Nation Caesar',
    '疯狂科学家凯撒吸入【死亡国度】并获得了该毒气的力量，转换而成的形态。':
        'Nhà khoa học điên cuồng Caesar hít vào Dead Nation và có được sức mạnh khí độc của nó, từ đó mà chuyển biến thành hình thái này.',
    '巴沙斯':
        'Basas',
    '黑胡子海贼团的第一队队长。外号“冠军”，是巨汉队长之一。':
        'Thuyền trưởng đầu tiên của băng hải tặc Râu Đen. Với biệt danh Champion, anh là một trong những thuyền trưởng khổng lồ.',
    '麦哲伦':
        'Magellan',
    '推进城署长。毒毒果实能力者，身形巨大，外形像撒旦，身后有恶魔翼，头上两只角其实是武器，能使“监狱最凶恶的犯人”臣服的男人。喜欢吃有毒的食物，因此每天有十多个小时在拉肚子。':
        'Tư lệnh Impel Down. Sở hữu trái Doku Doku, sau lưng có cánh ác ma, đầu có 2 sừng làm vũ khí, có thể khiến phạm nhân hung ác nhất thần phục. Thích ăn thức ăn có độc, nên hàng ngày có hơn 10 tiếng bị đau bụng.',
    '为唐吉诃德家族女仆兼杀手。武器果实的恶魔果实能力者，能将身体任何部分或整个身体变成枪炮刀剑等多种武器。':
        'Cô là hầu gái và sát thủ của gia đình Don Quixote. Người dùng có khả năng Trái ác quỷ của Trái cây vũ khí có thể biến bất kỳ bộ phận nào trên cơ thể hoặc toàn bộ cơ thể thành nhiều loại vũ khí như súng, kiếm, v.v.',
    '狐火锦卫门':
        'Foxfire Kinemon',
    '出身在“和之国”的武士，是一个十分嫌恶海贼，而且思想十分固执和传统，抱持“男尊女卑”思想的男人。':
        'Võ sĩ xuất thân từ “Nước Wano”, là một hải tặc hiểm ác, mà tư tưởng thì cố chấp và truyền thống, luôn có tư tưởng “Trọng nam khinh nữ”.',
    '波雅汉库克':
        'Boa Hancock',
    '世界政府公认的海贼“王下七武海”中唯一的女性，绰号海贼女帝，是亚马逊·百合，又名九蛇岛的现任皇帝和九蛇海贼团的船长。拥有黑长发、高挑身材且美貌出众，连手下和海军也被迷得神魂颠倒，个性有些高傲、自恋，手下皆以〝蛇姬大人〞来称呼她，拥有霸王色的霸气。':
        'Người phụ nữ duy nhất được Chính phủ TG công nhận là Thất Vũ Hải, là nữ hoàng Đảo Kuja và cũng là thuyền trưởng Băng Hải tặc Kuja. Có mái tóc đen dài, thân hình cao và dung mạo xuất chúng, tính cách cao ngạo, yêu bản thân.',
}

PATTERNS: dict[str, str] = {
    '击败所有部队':
        'Đánh bại tất cả các đội quân',
    '凯撒部队（一）':
        'Bộ đội Caesar (1)',
    '凯撒部队（二）':
        'Bộ đội Caesar (2)',
    '凯撒部队（三）':
        'Bộ đội Caesar (3)',
    '76201|100%掉落':
        '76201|100% rơi',
}

ENGLISH: dict[str, str] = {
    '我身上的紧身衣，是不是很性感~':
        "Isn't my tight suit sexy~",
    '你敢说我黄吗！':
        'You dare call me yellow?!',
    '……(我是一朵小小花)':
        '...(I am a little flower)',
    '……（花为谁开~）':
        '...(For whom does the flower bloom~)',
    '……（有肉了！）':
        '...(Meat at last!)',
    '昨天喝了奶昔，非常美味。':
        'I had a milkshake yesterday. Delicious.',
    '我是你的香蕉奶昔~':
        "I'm your banana milkshake~",
    '我跑得很快~':
        'I run really fast~',
    '我个头最高~':
        "I'm the tallest~",
    '……（我害怕寒冷）':
        "...(I'm afraid of the cold)",
    '谁说我们不是人类！我们只不过是多了两条腿。':
        "Who says we're not human! We just have two more legs.",
    '两条腿是跑不赢我们四条腿的！':
        "Two legs can't outrun our four!",
    '来和我进行一场一对一的比赛吧！':
        'Come and face me one on one!',
    '矮子！看到我的鼻毛了吗？':
        'Shorty! See my nose hair?',
    '我可是新世界横行的大海贼！':
        "I'm a great pirate who rules the New World!",
    '无敌是最寂寞的~':
        'Being invincible is the loneliest~',
    '错了！缺爱才是最寂寞的~':
        'Wrong! Lacking love is the loneliest~',
    '都错了！长得不帅才是最寂寞的~':
        "You're both wrong! Not being handsome is the loneliest~",
    '迷之生物，童话中的巨龙！这会是现实与虚幻的边界吗？':
        'Mysterious creatures, the dragons of fairy tales! Is this where reality meets fantasy?',
    '火焰炼狱般的生存环境，造就的将会是不一样的生物圈。':
        'A fiery inferno of a habitat breeds a very different kind of life.',
    '新世界的强劲海贼，肆无忌弹的抢夺者！':
        'Fierce New World pirates, raiders without restraint!',
    '终极奥兹':
        'Ultimate Oars',
    '来自冰之国，是500年前被称作“魔人”的狂战士，在世上留下震惊世界的“盗国传说”。':
        'A berserker from the land of ice, called a "demon" 500 years ago, who left behind the world-shaking legend of the "country thief".',
    '尤斯塔斯基德':
        'Eustass Kid',
    '出身南海的海贼，两年前“超新星”中赏金最高。果实能力者，能吸引铁制的物品，也能进行反射。是一名个性十分残暴的海贼。':
        'A pirate from the South Blue with the highest bounty among the "Supernovas" two years ago. A Devil Fruit user who draws in iron objects and can repel them too. A truly brutal pirate.',
    '发狂的辛德':
        'Crazy Cinder',
    '身体因不知名的原因而巨大化了的孩子，由于某种原因而发狂了。':
        'A child grown gigantic for unknown reasons, and driven mad by something.',
    '大砍刀罗恩':
        'Machete Ron',
    '下半身是蜘蛛的半人马，担任B栋门卫。庞克哈萨德原囚犯，武器为大砍刀。':
        "A centaur with a spider's lower body who guards Building B. A former Punk Hazard prisoner who fights with a machete.",
}

TEXTS = {**VIETNAMESE, **PATTERNS, **ENGLISH}

TABLES: dict[str, tuple[bytes, dict[str, dict[str, str]]]] = {
    "army.xml": (b"<army ", {"info": TEXTS, "vitorCondition": TEXTS}),
    "elitecopy.xml": (b"<elitecopy ", {"name": TEXTS, "info": TEXTS, "awardItem": TEXTS}),
    "heroes.xml": (b"<", {"name": TEXTS, "desc": TEXTS}),
    "boatBattle_hero.xml": (b"<boatBattle_hero ", {"name": TEXTS, "desc": TEXTS}),
}
