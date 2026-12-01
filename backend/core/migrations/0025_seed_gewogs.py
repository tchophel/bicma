# Generated data migration: the 205 Gewogs, each placed in its Dzongkhag.
# Source: OCHA ROAP / HDX administrative boundaries (level 2) via geoBoundaries (CC BY 3.0 IGO). An administrator can correct or add names under Master data.
from django.db import migrations

GEWOGS = {
    'Bumthang': ['Chhoekhor', 'Chhume', 'Tang', 'Ura'],
    'Chhukha': ['Bjachho', 'Bongo', 'Chapchha', 'Dala', 'Dungna', 'Geling', 'Getana', 'Logchina', 'Metap', 'Phuentsholing', 'Samphelling'],
    'Dagana': ['Deorali', 'Dorona', 'Drugyelgang', 'Gesarling', 'Gozhi', 'Kalidzingkha', 'Khipisa', 'Lajab', 'Lhamoizingkha', 'Nichula', 'Trashiding', 'Tsangkha', 'Tsendagang', 'Tseza'],
    'Gasa': ['Goenkhame', 'Goenkhatoe', 'Laya', 'Lunana'],
    'Haa': ['Bji', 'Gakiling', 'Katsho', 'Sama', 'Sombey', 'Uesu'],
    'Lhuentse': ['Gangzur', 'Jaray', 'Khoma', 'Kurtoe', 'Menbi', 'Metsho', 'Minjay', 'Tsenkhar'],
    'Mongar': ['Balam', 'Chaskhar', 'Chhali', 'Drametse', 'Drepung', 'Gongdue', 'Jurmey', 'Kengkhar', 'Mongar', 'Narang', 'Ngatshang', 'Saleng', 'Shermung', 'Silambi', 'Thangrong', 'Tsakaling', 'Tsamang'],
    'Paro': ['Doga', 'Dopshari', 'Doteng', 'Hungrel', 'Lamgong', 'Lungnyi', 'Naja', 'Shapa', 'Tsento', 'Wangchang'],
    'Pemagatshel': ['Chhimung', 'Chokhorling', 'Chongshing', 'Dechhenling', 'Dungmin', 'Khar', 'Nanong', 'Norbugang', 'Shumer', 'Yurung', 'Zobel'],
    'Punakha': ['Bapisa', 'Chhubu', 'Dzoma', 'Goenshari', 'Guma', 'Kabjisa', 'Lingmukha', 'Shengabjimi', 'Talo', 'Toepisa', 'Toewang'],
    'Samdrup Jongkhar': ['Dewathang', 'Gomdar', 'Jangchhubling', 'Langchhenphu', 'Lauri', 'Martshala', 'Pemathang', 'Phuntsthothang', 'Samrang', 'Serthig', 'Wangphu'],
    'Samtse': ['Bara', 'Biru', 'Chargharay', 'Chengmari', 'Denchhukha', 'Dorokha', 'Dungtoe', 'Namgyel Chhoeling', 'Pagli', 'Samtse', 'Sipsu', 'Tading', 'Tendu', 'Ugentse', 'Yoeseltse'],
    'Sarpang': ['Bhur', 'Chhuzagang', 'Dekiling', 'Doban', 'Gelephu', 'Hiley', 'Jigmichhoeling', 'Senge', 'Sherzhong', 'Shompangkha', 'Taklai', 'Umling'],
    'Thimphu': ['Chang', 'Dagala', 'Genye', 'Kawang', 'Lingzhi', 'Mewang', 'Naro', 'Soe'],
    'Trashigang': ['Bartsham', 'Bidung', 'Kanglung', 'Kangpara', 'Khaling', 'Lumang', 'Merak', 'Phongme', 'Radi', 'Sakteng', 'Samkhar', 'Shongphu', 'Thrimshing', 'Udzorong', 'Yangnyer'],
    'Trashiyangtse': ['Bumdeling', 'Jamkhar', 'Khamdang', 'Ramjar', 'Toetsho', 'Tomzhangtshen', 'Trashiyangtse', 'Yalang'],
    'Trongsa': ['Dragteng', 'Korphu', 'Langthil', 'Nubi', 'Tangsibji'],
    'Tsirang': ['Barzhong', 'Beteni', 'Dunglegang', 'Gosarling', 'Kikorthang', 'Mendrelgang', 'Patakla', 'Phuentenchhu', 'Rangthangling', 'Shemjong', 'Tsholingkhor', 'Tsirangtoe'],
    'Wangdue Phodrang': ['Athang', 'Bjena', 'Daga', 'Dangchhu', 'Gangte', 'Gasetsho Gom', 'Gasetsho Om', 'Kazhi', 'Nahi', 'Nyisho', 'Phangyuel', 'Phobji', 'Ruepisa', 'Sephu', 'Thedtsho'],
    'Zhemgang': ['Bardo', 'Bjoka', 'Gozhing', 'Nangkor', 'Ngangla', 'Pangkhar', 'Shingkhar', 'Trong'],
}


def seed(apps, schema_editor):
    Dzongkhag, Gewog = apps.get_model("core", "Dzongkhag"), apps.get_model("core", "Gewog")
    for dz_name, names in GEWOGS.items():
        dz = Dzongkhag.objects.filter(name__iexact=dz_name).first()
        if dz is None:  # a database without the Dzongkhag list yet: skip, nothing to attach to
            continue
        for name in names:
            Gewog.objects.get_or_create(dzongkhag=dz, name=name)


def unseed(apps, schema_editor):
    apps.get_model("core", "Gewog").objects.filter(complaints__isnull=True, issue_complaints__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0024_gewogs"), ("complaints", "0024_gewogs")]
    operations = [migrations.RunPython(seed, unseed)]
