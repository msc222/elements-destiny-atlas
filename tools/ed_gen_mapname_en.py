# -*- coding: utf-8 -*-
# 生成 tools/mapname_en.json：德文地图文件名 -> 英文地点名（键与 mapname_zh.json 相同）。
# 规则：剥离章节编号前缀，按词组表翻译，未匹配的打印出来人工补 override。
import json
import os
import re

TOOLS = r"E:\Steam\steamapps\common\Elements Destiny\_地图册\tools"
SRC = os.path.join(TOOLS, "mapname_en_raw_names.txt")
DEST = os.path.join(TOOLS, "mapname_en.json")

# 整体覆盖（个别不规则的名字）
OVERRIDES = {
    "Familie Costapoulos1 Stock": "Costapoulos Family (1st floor)",
    "Familie Järvinen (EG)": "Järvinen Family (ground floor)",
    "Familie Järvinen (OG)": "Järvinen Family (upper floor)",
    "Familie Käfer (EG)": "Käfer Family (ground floor)",
    "Familie Käfer (OG)": "Käfer Family (upper floor)",
    "Familie Bergström (EG)": "Bergström Family (ground floor)",
    "Familie Bergström (OG)": "Bergström Family (upper floor)",
    "Animos_Hinterkammer_Bibliothek": "Animos Rear Chamber Library",
    "Club für außergewöhnlich coole Typen (Eingang)": "Club for Exceptionally Cool Guys (entrance)",
    "Club für außergewöhnlich coole Typen (Hauptgebiet)": "Club for Exceptionally Cool Guys (main area)",
    "Versteck (Krpyta der Zeit)": "Hideout (Time Crypt)",  # 文件名里的 Krpyta 是游戏作者的拼写错误
    "Anmeldung & Reservierung": "Registration & Reservation",
    "After Credits Scene": "After Credits Scene",
    "Offizielle Prüfstelle": "Official Inspection Office",
    "Villa der Gepanzerten": "Villa of the Armored",
    "Unterschlupf des Alchemisten": "Alchemist's Hideout",
    "Molruns Rumpelkammer": "Molrun's Junk Room",
    "Stätte Corparias": "Corparia Site",
    "Stätte Corparias (Halle)": "Corparia Site (hall)",
    "Familie Sönmez (EG)": "Sönmez Family (ground floor)",
    "Familie Sönmez (OG)": "Sönmez Family (upper floor)",
}

# 词组替换（按出现顺序应用；长词组在前，避免被短词组抢先拆散）
RULES = [
    (r"^Katakomben von (.+)$", r"\1 Catacombs"),
    (r"^Küste von (.+)$", r"\1 Coast"),
    (r"^Mausoleum von (.+)$", r"\1 Mausoleum"),
    (r"^Kathedrale von (.+)$", r"\1 Cathedral"),
    (r"^Krypta der Zeit", "Time Crypt"),
    (r"^Ruinen Vaskoras(\s*\d*)$", r"Vaskora Ruins\1"),
    (r"^Schloss Lourant", "Lourant Castle"),
    (r"^Burg Ghaskaruh", "Ghaskaruh Castle"),
    (r"^Heiligtum Animos'(\s*\d*)", r"Animos Sanctuary\1"),
    (r"^Heiligtum Corparias(\s*\d*)", r"Corparia Sanctuary\1"),
    (r"^Verlies Corparias(\s*\d*)", r"Corparia Dungeon\1"),
    (r"^Militärbasis Kadrakos'?(.*)$", r"Kadrakos Military Base\1"),
    (r"^Familie (.+?)(\s*\(.*\))?$", r"\1 Family\2"),
    (r"^Steves Körper (\d+)? ?\((.+)\)$", r"Steve's Body \1(\2)"),
    (r"^Naus Haus", "Nau's House"),
    (r"^Gertrudes Haus", "Gertrude's House"),
    (r"^Hanlealeghusks Haus", "Hanlealeghusk's House"),
    (r"^Harleys Hütte", "Harley's Hut"),
    (r"^Erikas Albtraum", "Erika's Nightmare"),
    (r"^Karens Traum", "Karen's Dream"),
    (r"^Karens Geist", "Karen's Spirit"),
    (r"^Karens Albtraum", "Karen's Nightmare"),
    (r"^Karen Illusion", "Karen Illusion"),
    (r"^Lia Illusion(\s*\d*)$", r"Lia Illusion\1"),
    (r"^Maline Illusion", "Maline Illusion"),
    (r"^Matildas Tränen", "Matilda's Tears"),
    (r"^Valeries Versteck", "Valerie's Hideout"),
    (r"^Yasars Versteck", "Yasar's Hideout"),
    (r"^Ariessa Kolosseum", "Ariessa Colosseum"),
    (r"^Tempel der Erde(\s*\d*)$", r"Temple of Earth\1"),
    (r"^Tempel des Donners(\s*\d*)$", r"Temple of Thunder\1"),
    (r"^Tempel des Feuers(\s*\d*)$", r"Temple of Fire\1"),
    (r"^Tempel des Lichtes(\s*\d*)$", r"Temple of Light\1"),
    (r"^Titan der Erde", "Titan of Earth"),
    (r"^Titan des Donners", "Titan of Thunder"),
    (r"^Titan des Feuers", "Titan of Fire"),
    (r"^Titan des Lichtes", "Titan of Light"),
    (r"^Licht der Göttin(\s*\d*)$", r"Light of the Goddess\1"),
    (r"^Alte Kanalisation(\s*\d*)$", r"Old Sewers\1"),
    (r"^Bindungspfad", "Binding Path"),
    (r"^Casangebirge", "Casan Mountains"),
    (r"^Drachenfels", "Dragon's Rock"),
    (r"^Endlostiefen", "Endless Depths"),
    (r"^Frostiger Pfad", "Frosty Path"),
    (r"^Kerkergewölbe", "Dungeon Vault"),
    (r"^Klarfälle", "Klar Falls"),
    (r"^Lapiswüste", "Lapis Desert"),
    (r"^Riff des Nebels", "Mist Reef"),
    (r"^Schiff Ginevra", "Ginevra Ship"),
    (r"^Schleiersumpf", "Veil Swamp"),
    (r"^Verlassener Hafen", "Abandoned Harbor"),
    (r"^Verlassenes Archiv(\s*\d*)$", r"Abandoned Archive\1"),
    (r"^Wald der Findung", "Forest of Discovery"),
    (r"^Gemischtwarenladen", "General Store"),
    (r"^Gasthaus", "Inn"),
    (r"^Lagerhaus", "Warehouse"),
    (r"^Trainingsstätte", "Training Grounds"),
    (r"^Leerstehendes Haus", "Vacant House"),
    (r"^Haus zum Verkauf - Leer", "House for Sale - Vacant"),
    (r"^Haus zum Verkauf - Gekauft A", "House for Sale - Bought A"),
    (r"^Haus zum Verkauf - Gekauft B", "House for Sale - Bought B"),
    (r"^Haus zum Verkauf - Gekauft C", "House for Sale - Bought C"),
    (r"^Plateau der Könige", "Plateau of Kings"),
    (r"^Großer Baum", "Great Tree"),
    (r"^Versteckter Stollen", "Hidden Tunnel"),
    (r"^Karens Traum", "Karen's Dream"),
]

# 括号/后缀短语
SUFFIX = [
    (r"\(linker Außenturm\)", "(left outer tower)"),
    (r"\(linker Außenturm (\d+)\)", r"(left outer tower \1)"),
    (r"\(rechter Außenturm\)", "(right outer tower)"),
    (r"\(rechter Außenturm (\d+)\)", r"(right outer tower \1)"),
    (r"\(Verlassene Hütte\)", "(abandoned hut)"),
    (r"\(Großer Baum\)", "(great tree)"),
    (r"\(Halle\)", "(hall)"),
    (r"\(außen, Eingang\)", "(outside, entrance)"),
    (r"\(außen, Drachenfels\)", "(outside, Dragon's Rock)"),
    (r"\(Eingang (\d+)\)", r"(entrance \1)"),
    (r"\(Eingang\)", "(entrance)"),
    (r"\(Ausgang\)", "(exit)"),
    (r"\(Hauptgebiet\)", "(main area)"),
    (r"\(Hauptbereich (\d+)\)", r"(main area \1)"),
    (r"\(Hauptbereich\)", "(main area)"),
    (r"\(Haupthalle\)", "(main hall)"),
    (r"\(Hauptraum\)", "(main room)"),
    (r"\(Aussengebiet\)", "(outdoor area)"),
    (r"\(Zentrum\)", "(center)"),
    (r"\(Marktplatz\)", "(market square)"),
    (r"\(Waldweg\)", "(forest path)"),
    (r"\(Wald\)", "(forest)"),
    (r"\(Lichtung\)", "(clearing)"),
    (r"\(Kreuzung (\d+)\)", r"(crossroads \1)"),
    (r"\(Kreuzung\)", "(crossroads)"),
    (r"\(Straße\)", "(street)"),
    (r"\(Siedlung (\d+)\)", r"(settlement \1)"),
    (r"\(Hafen\)", "(harbor)"),
    (r"\(Anlegestelle\)", "(dock)"),
    (r"\(Insel Anlegestelle\)", "(island dock)"),
    (r"\(bei Kathedrale\)", "(by the cathedral)"),
    (r"\(Kathedrale\)", "(cathedral)"),
    (r"\(hinter dem Haus\)", "(behind the house)"),
    (r"\(Hinterhof\)", "(backyard)"),
    (r"\(Weg zum Hinterhof\)", "(path to the backyard)"),
    (r"\(Innen\)|\(innen\)", "(interior)"),
    (r"\(innen (\d+)\)", r"(interior \1)"),
    (r"\(Höhle\s?(\d+[-\d]*)\)", r"(cave \1)"),
    (r"\(Höhlen?(\d*)\)", r"(cave\1)"),
    (r"\(Erste Höhle\)", "(first cave)"),
    (r"\(Höhle mit Fred\)", "(cave with Fred)"),
    (r"\(See\)", "(lake)"),
    (r"\(Krater See\)", "(crater lake)"),
    (r"\(Berg\)", "(mountain)"),
    (r"\(Tal, unten\)", "(valley, lower)"),
    (r"\(Tal, oben\)", "(valley, upper)"),
    (r"\(Weg zum Tal\)", "(path to the valley)"),
    (r"\(Spitze\)", "(summit)"),
    (r"\(Süd\)", "(south)"),
    (r"\(Norden\)", "(north)"),
    (r"\(Osten\)", "(east)"),
    (r"\(zu Sylveran\)", "(to Sylveran)"),
    (r"\(nach Ariessa\)", "(to Ariessa)"),
    (r"\(zum frostigen Pfad\)", "(to the frosty path)"),
    (r"\(zum Schleiersumpf\)", "(to the Veil Swamp)"),
    (r"\(Vaskora\)", "(Vaskora)"),
    (r"\(Lunebris\)", "(Lunebris)"),
    (r"\(Solitas\)", "(Solitas)"),
    (r"\(Ruinen\)", "(ruins)"),
    (r"\(Hindernisparcour\)", "(obstacle course)"),
    (r"\(Leeres Haus\)", "(empty house)"),
    (r"\(Leeres Gasthaus EG\)", "(empty inn, ground floor)"),
    (r"\(Leeres Gasthaus OG\)", "(empty inn, upper floor)"),
    (r"\(Leeres Gasthaus UG\)", "(empty inn, basement)"),
    (r"\(EG\)", "(ground floor)"),
    (r"\(OG\)", "(upper floor)"),
    (r"\(UG\)", "(basement)"),
    (r"\(Keller (\d+)\)", r"(cellar \1)"),
    (r"\(Keller\)", "(cellar)"),
    (r"\(Dach\)", "(roof)"),
    (r"\(Flur\)", "(hallway)"),
    (r"\(Flur West\)", "(west hallway)"),
    (r"\(Flur Ost\)", "(east hallway)"),
    (r"\(Flur (\d+)\)", r"(hallway \1)"),
    (r"\(Flur zu Champs\)", "(hallway to Champs)"),
    (r"\(Spielplatz\)", "(playground)"),
    (r"\(Kaserne\)", "(barracks)"),
    (r"\(Waffenkammer\)", "(armory)"),
    (r"\(Schlafplätze\)", "(sleeping quarters)"),
    (r"\(Schlafraum\)", "(sleeping quarters)"),
    (r"\(Medizinzimmer\)", "(medical room)"),
    (r"\(Alborkhs Zimmer\)", "(Alborkh's room)"),
    (r"\(Alex Zimmer\)", "(Alex's room)"),
    (r"\(Karens Zimmer\)", "(Karen's room)"),
    (r"\(Königszimmer\)", "(king's room)"),
    (r"\(Lungenkammer\)", "(lung chamber)"),
    (r"\(Wassergrube\)", "(water pit)"),
    (r"\(Zellen\)", "(cells)"),
    (r"\(Übergang\)", "(transition)"),
    (r"\(Lagerraum\)", "(storage room)"),
    (r"\(Drachenstall\)", "(dragon stable)"),
    (r"\(Treppenhaus\)", "(stairwell)"),
    (r"\(Heiße Quelle\)", "(hot spring)"),
    (r"\(Jahreszeiten\)", "(seasons)"),
    (r"\(Feuerschalen\)", "(fire bowls)"),
    (r"\(Schachfiguren\)", "(chess pieces)"),
    (r"\(Barrieren\)", "(barriers)"),
    (r"\(Tor\)", "(gate)"),
    (r"\(Versammlungsraum\)", "(assembly hall)"),
    (r"\(Vorraum\)", "(anteroom)"),
    (r"\(Festsaal\)", "(banquet hall)"),
    (r"\(Kerker\)", "(dungeon)"),
    (r"\(Kopf\)", "(head)"),
    (r"\(Bibliothek\)", "(library)"),
    (r"\(Schalterraum\)", "(counter room)"),
    (r"\(Schalter\)", "(switch)"),
    (r"\(Thronsaal\)", "(throne room)"),
    (r"\(Schatzkammer\)", "(treasure chamber)"),
    (r"\(Vorratskammer\)", "(pantry)"),
    (r"\(Labor\)", "(laboratory)"),
    (r"\(Grube\)", "(pit)"),
    (r"\(Rätselraum (\d+)\)", r"(puzzle room \1)"),
    (r"\(Malines Versteck\)", "(Maline's hideout)"),
    (r"\(Harleys Hütte\)", "(Harley's hut)"),
    (r"\(Brunnen\)", "(well)"),
    (r"\(Arena\)", "(arena)"),
    (r"\(Kleine Arena\)", "(small arena)"),
    (r"\(zur kleinen Arena\)", "(to the small arena)"),
    (r"\(Champkammer\)", "(Champ's chamber)"),
    (r"\(Äther der Dunkelheit\)", "(Aether of Darkness)"),
    (r"\(Tarnoths Vorkammer\)", "(Tarnoth's antechamber)"),
    (r"\(Questbereich\)", "(quest area)"),
    (r"\(Wesleys Pfad\)", "(Wesley's path)"),
    (r"\(Seitenweg\)", "(side path)"),
    (r"\(Versteckter Stollen\)", "(hidden tunnel)"),
    (r"\(Versteckter Weg\)", "(hidden path)"),
    (r"\(Speiseröhre\)", "(esophagus)"),
    (r"\(Magen\)", "(stomach)"),
    (r"\(Lunge\)", "(lungs)"),
    (r"\(Weg zur Lunge\)", "(path to the lungs)"),
    (r"\(Weg zum Darm\)", "(path to the intestines)"),
    (r"\(Weg zum Kopf\)", "(path to the head)"),
    (r"\(Weg zum Gehirn\)", "(path to the brain)"),
    (r"\(Weg zum Drachenfels\)", "(path to Dragon's Rock)"),
    (r"\(Darm\)", "(intestines)"),
    (r"\(Gehirn\)", "(brain)"),
    (r"\(Enddarm\)", "(rectum)"),
    (r"\(Anus\)", "(anus)"),
    (r"\(Hütte\)", "(hut)"),
    (r"\(Links\)", "(left)"),
    (r"\(Gekauft A\)", "(Bought A)"),
    (r"\(Gekauft B\)", "(Bought B)"),
    (r"\(Gekauft C\)", "(Bought C)"),
    (r"\(vor 2463 Jahren\)", "(2463 years ago)"),
    (r"\(UG, Versammlungsraum\)", "(basement, assembly hall)"),
    (r"\(UG, Flur\)", "(basement, hallway)"),
    (r"\(UG, Vorraum\)", "(basement, anteroom)"),
    (r"\(UG, Wallace Kammer\)", "(basement, Wallace's chamber)"),
    (r"\(Main\)", "(main)"),
]

# 后置修正：调整语序（"Ondor 3 Catacombs" -> "Ondor Catacombs 3" 等）
POST_FIX = [
    (r"^(\w+) (\d+) Catacombs$", r"\1 Catacombs \2"),
    (r"^(\w+) (\d+) Coast$", r"\1 Coast \2"),
    (r"^(.+?) (\d+) Family$", r"\1 Family \2"),
    (r"^(.+?) \((.+?)\) Family (\d+)$", r"\1 Family (\2) \3"),
    (r"^Tirafea (\(.+?\)) Mausoleum$", r"Tirafea Mausoleum \1"),
    (r"^Tirafea (\(.+?\)) Cathedral$", r"Tirafea Cathedral \1"),
]


def translate(name):
    s = re.sub(r"^\d+([-_]\d+)?-", "", name)  # 剥离章节编号前缀
    if s in OVERRIDES:
        return OVERRIDES[s]
    for pattern, repl in RULES:
        s2 = re.sub(pattern, repl, s)
        if s2 != s:
            s = s2
            break
    for pattern, repl in SUFFIX:
        s = re.sub(pattern, repl, s)
    for pattern, repl in POST_FIX:
        s = re.sub(pattern, repl, s)
    # 未翻译干净的（残留德文特征：变音符号或德文虚词）视为失败
    if re.search(r"[äöüß]|\b(?:von|der|die|das|und|bei|zum|zur|vor)\b", s):
        return None
    return s.strip()


def main():
    names = [line.strip() for line in open(SRC, encoding="utf-8") if line.strip()]
    out = {}
    failed = []
    for name in names:
        en = translate(name)
        if en is None:
            failed.append(name)
        else:
            out[name] = en
    with open(DEST, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
    print("翻译 %d 个，失败 %d 个" % (len(out), len(failed)))
    for name in failed:
        print("  失败:", name)


if __name__ == "__main__":
    main()
