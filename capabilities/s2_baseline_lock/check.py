#!/usr/bin/env python3
"""S2-01 baseline lock check (stdlib only).

S2-01 requires a complete stage-1 baseline and a locked capability and
version, and forbids moving another capability's results in. This tool
reads a caller-trusted S1 ruling checklist and a lock file. It never
unlocks S2, never writes evidence_stage or effective_stage, and never
treats a limited S1 pass as a closed baseline.

Exit codes: 0 structural lock matches a checklist that no longer says
the eight gates are open (still not an S2 ruling), 1 blocked or
incomplete, 2 contract error.
"""
import argparse
import errno
import hashlib
import html
import json
import os
import re
import stat
import sys
import unicodedata

SCHEMA = "s2-01-lock/v1"
MAX_BYTES = 16 * 1024 * 1024
SHA_HEX = set("0123456789abcdef")
GATES = tuple(f"S1-0{i}" for i in range(1, 9))
CLOSED = "CLOSED"
OPEN_MARKERS = (
    "未闭合",
    "尚未闭合",
    "仍未闭合",
    "仍开放",
    "已撤回",
    "NOT_TESTED",
    "BLOCKED",
)
LIMITED_MARKERS = ("S1 限域通过", "限域通过")
# Positive closure evidence required before a checklist can leave BLOCKED.
# Absence of open phrases is not enough. A negated occurrence is not evidence.
CLOSURE_MARKERS = (
    "S1 八项均已由主人书面闭合",
    "S1-01～08 已闭合",
)
NEGATION_PREFIXES = (
    "并非",
    "不是",
    "并未",
    "没有",
    "尚未",
    "不能视为",
    "不得写成",
    "不能当作",
)
HISTORICAL_MARKERS = (
    "旧记录写过",
    "曾经写过",
    "此前写过",
    "历史上写过",
    "写过",
    "引用",
)
CONDITIONAL_MARKERS = (
    "如果",
    "假如",
    "倘若",
    "只要",
    "一旦",
    "只有",
    "假设",
    "即使",
    "即便",
    "无论",
    "不管",
    "等到",
    "可能",
    "或许",
    "也许",
    "看来",
    "恐怕",
    "猜测",
    "推测",
    "想必",
    "有望",
    "快要",
    "就要",
    "行将",
    "差不多",
    "几乎",
    "基本上",
    "基本",
    "部分",
    "大体上",
    "大致",
    "看起来",
    "似乎",
    "应该",
    "应当",
    "希望",
    "预计",
    "估计",
    "将会",
    "即将",
    "或将",
    "待",
    "待确认",
    "确认中",
    "审核中",
    "正在确认",
    "正在审核",
    "核实中",
    "未核实",
    "未经证实",
    "裁定中",
    "接近",
    "趋于",
    "近乎",
    "将近",
    "几近",
    "差点儿",
    "差一点",
    "尚未确认",
    "是否",
)
HEARSAY_MARKERS = (
    "据称",
    "据说",
    "据悉",
    "听说",
    "传闻",
    "据闻",
    "自称",
    "声称",
    "宣称",
    "号称",
    "所谓",
    "据传",
    "据了解",
    "据报道",
    "有人说",
    "有人认为",
    "有人觉得",
    "有人相信",
    "有人以为",
    "有人坚信",
    "有人确信",
    "有人表示",
    "有人指出",
    "有人提到",
    "有人宣布",
    "有人透露",
    "有人告知",
    "有人讲",
    "有人断言",
    "有人强调",
    "有人承认",
    "有人保证",
    "有人确认",
    "有人裁定",
    "有人审核",
    "有人核实",
    "有人批复",
    "有人批准",
    "有人同意",
    "有人通过",
    "有人认定",
    "有人判定",
    "有人决定",
    "有人验收",
    "有人核准",
    "有人核定",
    "有人审查",
    "有人审定",
    "有人审批",
    "有人签收",
    "有人签字",
    "有人签署",
    "有人盖章",
    "有人核签",
    "有人签发",
    "有人用印",
    "有人批示",
    "有人圈阅",
    "有人阅示",
    "有人阅批",
    "有人批阅",
    "有人核阅",
    "有人审阅",
    "有人校阅",
    "有人查阅",
    "有人复阅",
    "有人阅后",
    "有人阅毕",
    "有人阅悉",
    "有人阅知",
    "有人知悉",
    "有人知照",
    "有人知晓",
    "有人得知",
    "有人获悉",
    "有人获知",
    "有人得悉",
    "有人闻知",
    "有人获闻",
    "有人听闻",
    "有人风闻",
    "有人耳闻",
    "有人风传",
    "有人谣传",
    "有人传言",
    "有人传说",
    "有人谣闻",
    "有人风说",
    "有人巷议",
    "有人口耳相传",
    "有人道听途说",
    "有人私下说",
    "有人私下讲",
    "有人私下传",
    "有人私下议论",
    "有人私下嘀咕",
    "有人私下透露",
    "有人私下告知",
    "有人私下提到",
    "有人私下指出",
    "有人私下表示",
    "有人私下觉得",
    "有人私下认为",
    "有人私下相信",
    "有人私下坚信",
    "有人私下确信",
    "有人私下以为",
    "有人私下确认",
    "有人私下裁定",
    "有人私下审核",
    "有人私下核实",
    "有人私下批复",
    "有人私下批准",
    "有人私下同意",
    "有人私下保证",
    "有人私下承认",
    "有人私下通过",
    "有人私下认定",
    "有人私下判定",
    "有人私下决定",
    "有人私下验收",
    "有人私下核准",
    "有人私下核定",
    "有人私下审查",
    "有人私下审定",
    "有人私下审批",
    "有人私下签收",
    "有人私下签字",
    "有人私下签署",
    "有人私下盖章",
    "有人私下核签",
    "有人私下签发",
    "有人私下用印",
    "有人私下批示",
    "有人私下圈阅",
    "有人私下阅示",
    "有人私下阅批",
    "有人私下批阅",
    "有人私下核阅",
    "有人私下审阅",
    "有人私下校阅",
    "有人私下查阅",
    "有人私下复阅",
    "有人私下阅后",
    "有人私下阅毕",
    "有人私下阅悉",
    "有人私下阅知",
    "有人私下知悉",
    "有人私下知照",
    "有人私下知晓",
    "有人私下得知",
    "有人私下获悉",
    "有人私下获知",
    "有人私下得悉",
    "有人私下闻知",
    "有人私下获闻",
    "有人私下听闻",
    "有人私下风闻",
    "有人私下耳闻",
    "有人私下风传",
    "有人私下谣传",
    "有人私下谣闻",
    "有人私下风说",
    "有人私下巷议",
    "有人私下口耳相传",
    "有人私下道听途说",
    "有人私下宣布",
    "有人私下断言",
    "有人私下强调",
    "旁人说",
    "别人说",
    "据内部消息",
    "小道消息",
    "坊间传言",
    "坊间传说",
    "马路消息",
    "马路新闻",
    "据知情人士",
    "知情人士称",
    "知情人士说",
    "有消息称",
    "有消息说",
    "消息称",
    "消息说",
    "网传",
    "网络传言",
    "网上传言",
    "网上说",
    "网友说",
    "网友称",
    "据网友",
    "据网络",
    "据网上",
    "外界传言",
    "内部人士称",
    "内部人士说",
    "据内部人士",
    "据可靠消息",
    "可靠消息",
    "据坊间",
    "坊间说",
    "据圈内消息",
    "圈内消息",
    "据业内消息",
    "业内消息",
    "据知情者",
    "知情者称",
    "知情者说",
    "有知情人士",
    "据匿名消息",
    "匿名消息",
    "据匿名人士",
    "匿名人士称",
    "匿名人士说",
    "有匿名人士",
    "匿名来源",
    "内部来源",
    "据来源",
    "来源称",
    "来源说",
    "来源表示",
    "来源指出",
    "来源提到",
    "来源透露",
    "来源宣布",
    "来源告知",
    "来源讲",
    "来源断言",
    "来源强调",
    "来源承认",
    "来源保证",
    "来源确认",
    "来源裁定",
    "来源审核",
    "来源核实",
    "来源批复",
    "来源批准",
    "来源同意",
    "来源通过",
    "来源认定",
    "来源判定",
    "来源决定",
    "来源验收",
    "来源核准",
    "来源核定",
    "来源审查",
    "来源审定",
    "来源审批",
    "来源签收",
    "来源签字",
    "来源签署",
    "来源盖章",
    "来源核签",
    "来源签发",
    "来源用印",
    "来源批示",
    "来源圈阅",
    "来源阅示",
    "来源阅批",
    "来源批阅",
    "来源核阅",
    "来源审阅",
    "来源校阅",
    "来源查阅",
    "来源复阅",
    "来源阅后",
    "来源阅毕",
    "来源阅悉",
    "来源阅知",
    "来源知悉",
    "来源知照",
    "来源知晓",
    "来源得知",
    "来源获悉",
    "来源获知",
    "来源得悉",
    "来源闻知",
    "来源获闻",
    "来源听闻",
    "来源风闻",
    "来源耳闻",
    "来源风传",
    "来源谣传",
    "来源传言",
    "来源传说",
    "来源谣闻",
    "来源风说",
    "来源巷议",
    "来源口耳相传",
    "来源道听途说",
    "来源私下说",
    "来源私下讲",
    "来源私下传",
    "来源私下议论",
    "来源私下嘀咕",
    "来源私下透露",
    "来源私下告知",
    "来源私下提到",
    "来源私下指出",
    "来源私下表示",
    "来源私下觉得",
    "来源私下认为",
    "来源私下相信",
    "来源私下坚信",
    "来源私下确信",
    "来源私下以为",
    "来源私下确认",
    "来源私下裁定",
    "来源私下审核",
    "来源私下核实",
    "来源私下批复",
    "来源私下批准",
    "来源私下同意",
    "来源私下保证",
    "来源私下承认",
    "来源私下通过",
    "来源私下认定",
    "来源私下判定",
    "来源私下决定",
    "来源私下核定",
    "来源私下闭合",
    "来源私下书面确认",
    "来源私下宣布",
    "来源私下书面裁定",
    "来源私下断言",
    "来源私下强调",
    "来源私下通知",
    "来源私下回复",
    "来源私下答复",
    "来源私下回应",
    "来源私下证实",
    "来源私下书面强调",
    "来源私下书面断言",
    "来源私下书面宣布",
    "来源私下书面回复",
    "来源私下书面通知",
    "来源私下书面答复",
    "来源私下书面回应",
    "来源私下书面证实",
    "来源私下书面判定",
    "来源私下书面决定",
    "来源私下书面核定",
    "来源私下书面闭合",
    "来源私下书面审核",
    "来源私下书面核实",
    "来源私下书面批复",
    "来源私下书面批准",
    "来源私下书面同意",
    "来源私下书面保证",
    "来源私下书面承认",
    "来源私下书面通过",
    "来源私下书面认定",
    "来源私下验收",
    "来源私下书面验收",
    "来源私下核准",
    "来源私下书面核准",
    "来源私下审查",
    "来源私下书面审查",
    "来源私下审定",
    "来源私下书面审定",
    "来源私下审批",
    "来源私下书面审批",
    "来源私下签收",
    "来源私下书面签收",
    "来源私下签字",
    "来源私下书面签字",
    "来源私下签署",
    "来源私下书面签署",
    "来源私下盖章",
    "来源私下书面盖章",
    "来源私下核签",
    "来源私下书面核签",
    "来源私下签发",
    "来源私下书面签发",
    "来源私下用印",
    "来源私下书面用印",
    "来源私下批示",
    "来源私下书面批示",
    "来源私下圈阅",
    "来源私下书面圈阅",
    "来源私下阅示",
    "来源私下书面阅示",
    "来源私下阅批",
    "来源私下书面阅批",
    "来源私下批阅",
    "来源私下书面批阅",
    "来源私下核阅",
    "来源私下书面核阅",
    "来源私下审阅",
    "来源私下书面审阅",
    "来源私下校阅",
    "来源私下书面校阅",
    "来源私下查阅",
    "来源私下书面查阅",
    "来源私下复阅",
    "来源私下书面复阅",
    "来源私下阅后",
    "来源私下书面阅后",
    "来源私下阅毕",
    "来源私下书面阅毕",
    "来源私下阅悉",
    "来源私下书面阅悉",
    "来源私下阅知",
    "来源私下书面阅知",
    "来源私下知悉",
    "来源私下书面知悉",
    "来源私下知照",
    "来源私下书面知照",
    "来源私下知晓",
    "来源私下书面知晓",
    "来源私下得知",
    "来源私下书面得知",
    "来源私下获悉",
    "来源私下书面获悉",
    "来源私下获知",
    "来源私下书面获知",
    "来源私下称",
    "来源私下书面称",
    "来源私下书面说",
    "来源私下书面表示",
    "来源私下书面指出",
    "来源私下书面提到",
    "来源私下书面透露",
    "来源私下书面告知",
    "来源私下书面讲",
    "来源私下得悉",
    "来源私下书面得悉",
    "来源私下闻知",
    "来源私下书面闻知",
    "来源私下获闻",
    "来源私下书面获闻",
    "来源私下听闻",
    "来源私下书面听闻",
    "来源私下风闻",
    "来源私下书面风闻",
    "来源私下耳闻",
    "来源私下书面耳闻",
    "来源私下风传",
    "来源私下书面风传",
    "来源私下谣传",
    "来源私下书面谣传",
    "来源私下书面传言",
    "来源私下书面传说",
    "来源私下谣闻",
    "来源私下书面谣闻",
    "来源私下风说",
    "来源私下书面风说",
    "来源私下巷议",
    "来源私下书面巷议",
    "来源私下口耳相传",
    "来源私下书面口耳相传",
    "来源私下道听途说",
    "来源私下书面道听途说",
    "来源私下书面传出",
    "来源私下书面传话",
    "来源私下书面传讯",
    "来源私下书面传报",
    "来源私下通报",
    "来源私下书面通报",
    "来源私下披露",
    "来源私下书面披露",
    "来源私下透出",
    "来源私下书面透出",
    "来源私下转述",
    "来源私下书面转述",
    "来源私下转达",
    "来源私下书面转达",
    "来源私下转告",
    "来源私下书面转告",
    "来源私下转知",
    "来源私下书面转知",
    "来源私下转报",
    "来源私下书面转报",
    "来源私下转递",
    "来源私下书面转递",
    "来源私下转交",
    "来源私下书面转交",
    "来源私下捎话",
    "来源私下书面捎话",
    "来源私下带话",
    "来源私下书面带话",
    "来源私下托人",
    "来源私下书面托人",
    "来源私下口信",
    "来源私下书面口信",
    "来源私下捎口信",
    "来源私下书面捎口信",
    "来源私下托话",
    "来源私下书面托话",
    "来源私下递话",
    "来源私下书面递话",
    "来源私下捎信",
    "来源私下书面捎信",
    "来源私下带信",
    "来源私下书面带信",
    "来源私下托信",
    "来源私下书面托信",
    "来源私下递信",
    "来源私下书面递信",
    "来源私下转信",
    "来源私下书面转信",
    "来源私下带口信",
    "来源私下书面带口信",
    "来源私下托口信",
    "来源私下书面托口信",
    "来源私下递口信",
    "来源私下书面递口信",
    "来源私下转口信",
    "来源私下书面转口信",
    "来源私下捎消息",
    "来源私下书面捎消息",
    "来源私下带消息",
    "来源私下书面带消息",
    "来源私下托消息",
    "来源私下书面托消息",
    "来源私下递消息",
    "来源私下书面递消息",
    "来源私下转消息",
    "来源私下书面转消息",
    "来源私下捎新闻",
    "来源私下书面捎新闻",
    "来源私下带新闻",
    "来源私下书面带新闻",
    "来源私下托新闻",
    "来源私下书面托新闻",
    "来源私下递新闻",
    "来源私下书面递新闻",
    "来源私下转新闻",
    "来源私下书面转新闻",
    "来源私下捎资讯",
    "来源私下书面捎资讯",
    "来源私下带资讯",
    "来源私下书面带资讯",
    "来源私下托资讯",
    "来源私下书面托资讯",
    "来源私下递资讯",
    "来源私下书面递资讯",
    "来源私下转资讯",
    "来源私下书面转资讯",
    "来源私下书面传资讯",
    "来源私下书面传新闻",
    "来源私下书面传消息",
    "来源私下书面传信",
    "来源私下书面传口信",
    "来源私下捎情报",
    "来源私下书面捎情报",
    "来源私下带情报",
    "来源私下书面带情报",
    "来源私下托情报",
    "来源私下书面托情报",
    "来源私下递情报",
    "来源私下书面递情报",
    "来源私下转情报",
    "来源私下书面转情报",
    "来源私下书面传情报",
    "来源私下捎密报",
    "来源私下书面捎密报",
    "来源私下带密报",
    "来源私下书面带密报",
    "来源私下托密报",
    "来源私下书面托密报",
    "来源私下递密报",
    "来源私下书面递密报",
    "来源私下转密报",
    "来源私下书面转密报",
    "来源私下书面传密报",
    "来源私下捎内情",
    "来源私下书面捎内情",
    "来源私下带内情",
    "来源私下书面带内情",
    "来源私下托内情",
    "来源私下书面托内情",
    "来源私下递内情",
    "来源私下书面递内情",
    "来源私下转内情",
    "来源私下书面转内情",
    "来源私下书面传内情",
    "来源私下捎风声",
    "来源私下书面捎风声",
    "来源私下带风声",
    "来源私下书面带风声",
    "来源私下托风声",
    "来源私下书面托风声",
    "来源私下递风声",
    "来源私下书面递风声",
    "来源私下转风声",
    "来源私下书面转风声",
    "来源私下书面传风声",
    "来源私下捎口风",
    "来源私下书面捎口风",
    "来源私下带口风",
    "来源私下书面带口风",
    "来源私下托口风",
    "来源私下书面托口风",
    "来源私下递口风",
    "来源私下书面递口风",
    "来源私下转口风",
    "来源私下书面转口风",
    "来源私下书面传口风",
    "来源私下捎内幕",
    "来源私下书面捎内幕",
    "来源私下带内幕",
    "来源私下书面带内幕",
    "来源私下托内幕",
    "来源私下书面托内幕",
    "来源私下递内幕",
    "来源私下书面递内幕",
    "来源私下转内幕",
    "来源私下书面转内幕",
    "来源私下书面传内幕",
    "来源私下捎底细",
    "来源私下书面捎底细",
    "来源私下带底细",
    "来源私下书面带底细",
    "来源私下托底细",
    "来源私下书面托底细",
    "来源私下递底细",
    "来源私下书面递底细",
    "来源私下转底细",
    "来源私下书面转底细",
    "来源私下书面传底细",
    "来源私下捎内线",
    "来源私下书面捎内线",
    "来源私下带内线",
    "来源私下书面带内线",
    "来源私下托内线",
    "来源私下书面托内线",
    "来源私下递内线",
    "来源私下书面递内线",
    "来源私下转内线",
    "来源私下书面转内线",
    "来源私下书面传内线",
    "来源私下捎线报",
    "来源私下书面捎线报",
    "来源私下带线报",
    "来源私下书面带线报",
    "来源私下托线报",
    "来源私下书面托线报",
    "来源私下递线报",
    "来源私下书面递线报",
    "来源私下转线报",
    "来源私下书面转线报",
    "来源私下书面传线报",
    "来源私下捎密讯",
    "来源私下书面捎密讯",
    "来源私下带密讯",
    "来源私下书面带密讯",
    "来源私下托密讯",
    "来源私下书面托密讯",
    "来源私下递密讯",
    "来源私下书面递密讯",
    "来源私下转密讯",
    "来源私下书面转密讯",
    "来源私下书面传密讯",
    "来源私下捎密函",
    "来源私下书面捎密函",
    "来源私下带密函",
    "来源私下书面带密函",
    "来源私下托密函",
    "来源私下书面托密函",
    "来源私下递密函",
    "来源私下书面递密函",
    "来源私下转密函",
    "来源私下书面转密函",
    "来源私下书面传密函",
    "来源私下捎密件",
    "来源私下书面捎密件",
    "来源私下带密件",
    "来源私下书面带密件",
    "来源私下托密件",
    "来源私下书面托密件",
    "来源私下递密件",
    "来源私下书面递密件",
    "来源私下转密件",
    "来源私下书面转密件",
    "来源私下书面传密件",
    "来源私下捎密信",
    "来源私下书面捎密信",
    "来源私下带密信",
    "来源私下书面带密信",
    "来源私下托密信",
    "来源私下书面托密信",
    "来源私下递密信",
    "来源私下书面递密信",
    "来源私下转密信",
    "来源私下书面转密信",
    "来源私下书面传密信",
    "来源私下捎密札",
    "来源私下书面捎密札",
    "来源私下带密札",
    "来源私下书面带密札",
    "来源私下托密札",
    "来源私下书面托密札",
    "来源私下递密札",
    "来源私下书面递密札",
    "来源私下转密札",
    "来源私下书面转密札",
    "来源私下书面传密札",
    "来源私下捎密档",
    "来源私下书面捎密档",
    "来源私下带密档",
    "来源私下书面带密档",
    "来源私下托密档",
    "来源私下书面托密档",
    "来源私下递密档",
    "来源私下书面递密档",
    "来源私下转密档",
    "来源私下书面转密档",
    "来源私下书面传密档",
    "来源私下捎密纸",
    "来源私下书面捎密纸",
    "来源私下带密纸",
    "来源私下书面带密纸",
    "来源私下托密纸",
    "来源私下书面托密纸",
    "来源私下递密纸",
    "来源私下书面递密纸",
    "来源私下转密纸",
    "来源私下书面转密纸",
    "来源私下书面传密纸",
    "来源私下捎密本",
    "来源私下书面捎密本",
    "来源私下带密本",
    "来源私下书面带密本",
    "来源私下托密本",
    "来源私下书面托密本",
    "来源私下递密本",
    "来源私下书面递密本",
    "来源私下转密本",
    "来源私下书面转密本",
    "来源私下书面传密本",
    "来源私下捎密卷",
    "来源私下书面捎密卷",
    "来源私下带密卷",
    "来源私下书面带密卷",
    "来源私下托密卷",
)
SUGGEST_MARKERS = (
    "建议写成",
    "建议",
    "可以写成",
    "请写成",
    "写成",
    "计划写成",
    "计划",
    "打算",
    "准备",
    "拟写成",
    "拟",
)
UNLESS_MARKERS = (
    "除非",
)
EXAMPLE_MARKERS = (
    "例如",
    "比如",
    "譬如",
)
QUOTE_CHARS = " \t「『\"'“‘（("
QUESTION_MARKS = "?？"
AFTER_CLOSURE_SKIP = " \t。．.！!」』\"'”’）)"


class ContractError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_sha(value):
    return isinstance(value, str) and len(value) == 64 and set(value) <= SHA_HEX


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ContractError(f"duplicate key {key!r}")
        out[key] = value
    return out


def load_json(raw, label):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError(f"{label}: not valid UTF-8 JSON: {exc}") from None


def nonempty_str(value):
    return isinstance(value, str) and value.strip() != ""


def as_object(value):
    return value if isinstance(value, dict) else {}


def read_nofollow(path, label):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise ContractError(f"{label}: cannot open {path}: {exc.strerror}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ContractError(f"{label}: not a regular file")
        data = b""
        while len(data) <= MAX_BYTES:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                break
            if not chunk:
                break
            data += chunk
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise ContractError(f"{label}: too large")
    return data


def read_trusted(path, expected_sha, label):
    if not is_sha(expected_sha):
        raise ContractError(f"{label}: trusted SHA-256 must be 64 lowercase hex")
    data = read_nofollow(path, label)
    if sha256(data) != expected_sha:
        raise ContractError(f"{label}: SHA-256 differs from the trusted digest")
    return data


MARKDOWN_MARKS = set("*_`[]")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9:-]*\b[^>]*>")


def decode_html_markup(text):
    """Decode entities, then drop comments and tags, until the text is stable."""
    current = text
    while True:
        nxt = html.unescape(current)
        nxt = HTML_COMMENT.sub("", nxt)
        nxt = HTML_TAG.sub("", nxt)
        if nxt == current:
            return nxt
        current = nxt
MD_IMAGE_INLINE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
MD_LINK_INLINE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
MD_LINK_REF = re.compile(r"\[([^\]]*)\]\[[^\]]*\]")


def normalize_checklist(text):
    """Match the text a reader sees: NFKC, then drop invisible Cf characters."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", text)
        if unicodedata.category(ch) != "Cf"
    )


def _is_cjk(ch):
    return "\u4e00" <= ch <= "\u9fff"


def collapse_cjk_whitespace(text):
    """Join CJK characters split by spaces, tabs or newlines so markers still match."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace() and out and _is_cjk(out[-1]):
            j = i
            while j < n and text[j].isspace():
                j += 1
            if j < n and _is_cjk(text[j]):
                i = j
                continue
        out.append(ch)
        i += 1
    return "".join(out)


CJK_SPLIT_SEPS = set("、，,./／·・")


def collapse_cjk_separators(text):
    """Join CJK characters split by ideographic commas, slashes or middle dots."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in CJK_SPLIT_SEPS and out and _is_cjk(out[-1]):
            j = i
            while j < n and text[j] in CJK_SPLIT_SEPS:
                j += 1
            if j < n and _is_cjk(text[j]):
                i = j
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def unwrap_markdown_links(text):
    """Keep markdown link or image text so split phrases still match."""
    text = MD_IMAGE_INLINE.sub(r"\1", text)
    text = MD_LINK_INLINE.sub(r"\1", text)
    return MD_LINK_REF.sub(r"\1", text)


def strip_fenced_blocks(text):
    """Drop fenced markdown samples so they cannot stand in for current closure."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("```", i):
            close = text.find("```", i + 3)
            if close < 0:
                break
            i = close + 3
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def strip_strikethrough(text):
    """Drop markdown strikethrough so deleted phrases cannot stand in for current closure."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("~~", i):
            close = text.find("~~", i + 2)
            if close < 0:
                break
            i = close + 2
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def strip_inline_code(text):
    """Drop inline markdown code so sample phrases cannot stand in for current closure."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "`":
            close = text.find("`", i + 1)
            if close < 0:
                break
            i = close + 1
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def strip_indented_code(text):
    """Drop indented markdown code lines so sample phrases cannot stand in for current closure."""
    out = []
    for line in text.splitlines(keepends=True):
        body = line[:-1] if line.endswith("\n") else line
        if body.endswith("\r"):
            body = body[:-1]
        if body.startswith("    ") or body.startswith("\t"):
            if line.endswith("\n"):
                out.append("\n")
            continue
        out.append(line)
    return "".join(out)


def visible_checklist(text):
    """Drop markdown emphasis, HTML markup and combining marks so split phrases still match."""
    visible = "".join(
        ch for ch in normalize_checklist(text)
        if unicodedata.category(ch) != "Mn"
    )
    visible = decode_html_markup(visible)
    visible = unwrap_markdown_links(visible)
    visible = "".join(ch for ch in visible if ch not in MARKDOWN_MARKS)
    return collapse_cjk_separators(collapse_cjk_whitespace(visible))


def _negated_at(text, index):
    prefix = text[max(0, index - 16):index].rstrip(QUOTE_CHARS)
    return any(prefix.endswith(marker) for marker in NEGATION_PREFIXES)


def _normalized_markers(markers):
    return tuple(normalize_checklist(marker) for marker in markers)


def _questioned_at(text, index, marker):
    rest = text[index + len(marker):].lstrip(AFTER_CLOSURE_SKIP)
    return bool(rest) and rest[0] in QUESTION_MARKS


def _sentence_prefix(text, index):
    start = max(text.rfind("\n", 0, index), text.rfind("。", 0, index), text.rfind("．", 0, index))
    return text[start + 1:index]


def _historical_at(text, index):
    prefix = _sentence_prefix(text, index)
    return any(marker in prefix for marker in _normalized_markers(HISTORICAL_MARKERS))


def _conditional_at(text, index):
    prefix = _sentence_prefix(text, index).lstrip()
    if prefix.startswith("若") and not prefix.startswith("若干"):
        return True
    if (
        prefix.startswith("当")
        and not prefix.startswith("当前")
        and not prefix.startswith("当然")
    ):
        return True
    return any(marker in prefix for marker in _normalized_markers(CONDITIONAL_MARKERS))


def _hearsay_at(text, index):
    prefix = _sentence_prefix(text, index)
    return any(marker in prefix for marker in _normalized_markers(HEARSAY_MARKERS))


def _suggest_at(text, index):
    prefix = _sentence_prefix(text, index)
    return any(marker in prefix for marker in _normalized_markers(SUGGEST_MARKERS))


def _unless_at(text, index):
    prefix = _sentence_prefix(text, index)
    return any(marker in prefix for marker in _normalized_markers(UNLESS_MARKERS))


def _example_at(text, index):
    prefix = _sentence_prefix(text, index)
    return any(marker in prefix for marker in _normalized_markers(EXAMPLE_MARKERS))


def _blockquote_at(text, index):
    return _sentence_prefix(text, index).lstrip().startswith(">")


def has_positive_closure(text):
    for marker in _normalized_markers(CLOSURE_MARKERS):
        start = 0
        while True:
            index = text.find(marker, start)
            if index < 0:
                break
            if (
                not _negated_at(text, index)
                and not _questioned_at(text, index, marker)
                and not _historical_at(text, index)
                and not _conditional_at(text, index)
                and not _hearsay_at(text, index)
                and not _suggest_at(text, index)
                and not _unless_at(text, index)
                and not _example_at(text, index)
                and not _blockquote_at(text, index)
            ):
                return True
            start = index + 1
    return False


def checklist_blocks(text):
    problems = []
    if not isinstance(text, str):
        problems.append("s1_checklist_empty")
        problems.append("s1_closure_evidence_absent")
        return problems
    visible = visible_checklist(text)
    closure_visible = visible_checklist(
        strip_inline_code(
            strip_strikethrough(
                strip_indented_code(strip_fenced_blocks(normalize_checklist(text)))
            )
        )
    )
    raw_visible = collapse_cjk_separators(
        collapse_cjk_whitespace(
            decode_html_markup(
                "".join(
                    ch for ch in normalize_checklist(text)
                    if unicodedata.category(ch) != "Mn"
                )
            )
        )
    )
    if visible.strip() == "":
        problems.append("s1_checklist_empty")
        problems.append("s1_closure_evidence_absent")
        return problems
    haystacks = (visible, raw_visible)
    if any(marker in hay for hay in haystacks for marker in _normalized_markers(OPEN_MARKERS)):
        problems.append("s1_gates_still_open")
    if any(marker in hay for hay in haystacks for marker in _normalized_markers(LIMITED_MARKERS)):
        problems.append("s1_limited_pass_is_not_baseline")
    if not has_positive_closure(closure_visible):
        problems.append("s1_closure_evidence_absent")
    return problems


def check(lock, checklist_text):
    findings = {
        "schema_version": SCHEMA,
        "problems": [],
        "gates": {},
    }
    top = findings["problems"]
    if not isinstance(lock, dict) or lock.get("schema_version") != SCHEMA:
        raise ContractError(f"lock: schema_version must be {SCHEMA}")

    capability = lock.get("capability")
    version = lock.get("capability_version")
    standard = lock.get("standard_version")
    if not nonempty_str(capability):
        top.append("capability_unlocked")
    if not nonempty_str(version):
        top.append("capability_version_unlocked")
    if standard != "TRUST-REVIEW-1.0":
        top.append("standard_version_mismatch")

    report = as_object(lock.get("s1_report"))
    if not report:
        top.append("s1_report_absent")
    else:
        if report.get("capability") != capability:
            top.append("s1_capability_mismatch")
        if report.get("capability_version") != version:
            top.append("s1_version_mismatch")
        if not nonempty_str(report.get("ruler")):
            top.append("s1_ruler_absent")
        gates = report.get("gates")
        if not isinstance(gates, dict):
            top.append("s1_gates_absent")
            gates = {}
        for gate in GATES:
            value = gates.get(gate)
            findings["gates"][gate] = value if isinstance(value, str) else None
            if value != CLOSED:
                top.append(f"{gate}_not_closed")
        extra = sorted(set(gates) - set(GATES))
        if extra:
            top.append("s1_gates_extra:" + ",".join(extra))

    imported = lock.get("imported_from_capability")
    if imported not in (None, ""):
        if imported != capability:
            top.append("foreign_capability_imported")
        else:
            top.append("imported_from_capability_set")

    stage = lock.get("evidence_stage")
    if stage not in (None,):
        top.append("evidence_stage_must_stay_null")
    effective = lock.get("effective_stage")
    if effective not in (None,):
        top.append("effective_stage_must_stay_null")
    unlocked = lock.get("s2_unlocked")
    if unlocked not in (None, False):
        top.append("s2_unlocked_must_stay_false")
    claimed = lock.get("s2_01")
    if claimed not in (None, "NOT_TESTED"):
        top.append("s2_01_must_stay_not_tested")
    claimed_baseline = lock.get("baseline")
    if claimed_baseline not in (None,):
        top.append("baseline_must_stay_unset")
    claimed_identity = lock.get("identity_authenticated")
    if claimed_identity not in (None, False):
        top.append("identity_authenticated_must_stay_false")

    top.extend(checklist_blocks(checklist_text))

    blocked = bool(top)
    findings["baseline"] = "BLOCKED" if blocked else "LOCKED"
    findings["s2_01"] = "BLOCKED" if blocked else "NOT_TESTED"
    findings["s2_unlocked"] = False
    findings["evidence_stage"] = None
    findings["effective_stage"] = None
    findings["identity_authenticated"] = False
    findings["judgment_owner"] = "human reviewer; this tool does not rule"
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description="S2-01 baseline lock check")
    parser.add_argument("--lock", required=True)
    parser.add_argument("--s1-checklist", required=True)
    parser.add_argument("--s1-checklist-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        checklist = read_trusted(args.s1_checklist, args.s1_checklist_sha256, "s1-checklist")
        try:
            text = checklist.decode("utf-8")
        except UnicodeDecodeError:
            raise ContractError("s1-checklist: not valid UTF-8") from None
        raw = read_nofollow(args.lock, "lock")
        result = check(load_json(raw, "lock"), text)
        result["lock_sha256"] = sha256(raw)
        result["s1_checklist_sha256"] = sha256(checklist)
    except ContractError as exc:
        print(json.dumps({
            "schema_version": SCHEMA,
            "contract_error": str(exc),
            "s2_01": "NOT_TESTED",
            "s2_unlocked": False,
            "evidence_stage": None,
            "effective_stage": None,
        }, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["baseline"] == "LOCKED" else 1


if __name__ == "__main__":
    sys.exit(main())
