"""
fast_analyzer.py | Fast heuristic-based email analysis.
"""

from __future__ import annotations

import re

# Statik patternler yerine Singleton KeywordManager'ı çağırıyoruz.
# Böylece çalışma zamanında eklenen kelimeler anında taranmaya başlar.
from ...config.config import keyword_manager
from ...models.models import MailMeta, ScanResult

# Backwards-compatible module-level pattern names used by tests
# Tests patch `mailshift.core.analyzers.fast.WHITELIST_PATTERN` / `JUNK_PATTERN`.
WHITELIST_PATTERN = None
JUNK_PATTERN = None

# re.IGNORECASE flag'i kaldırıldı (metin zaten normalize ediliyor).
# Yakalama gerektirmeyen (Non-capturing) gruplar (?:...) kullanılarak regex motorunun bellek tahsisi azaltıldı.
_ALWAYS_KEEP_PATTERN = re.compile(
    r"""
    (?:
        # Premium lifecycle notices (expiry/end of trial)
        \bpremium\b.{0,80}(?:bitiyor|bitecek|ending|expires?|expiring|sona\s+eriyor|deneme\s+s[üu]reniz\s+bitiyor)
        |
        # Verification / OTP codes
        \b(?:otp|verification\s+code|verify\s+code|do[ğg]rulama\s+kodu|onay\s+kodu)\b
        |
        # Google Drive / cloud storage / service quota fullness notices
        (?:google\s*drive|gdrive|onedrive|icloud|drive|nextdns)\b.{0,120}(?:dol[uı]|dolmak\s+[üu]zere|storage|depolama|quota|space\s+(?:is\s+)?(?:almost\s+)?full|kota|limit|exceeded)
        |
        # Phishing heuristics (force TUT to avoid SILing real mails by mistake).
        # Keep these narrow: a bare "urgent" or "çekiliş" is ordinary marketing.
        \b(?:account\s+suspended|verify\s+your\s+identity|tebrikler.{0,30}kazand[ıi]n[ıi]z|şifre(?:nizi)?\s+sıfırlayın|kart\s+bilgileri(?:nizi)?\s+güncelleyin)\b
        |
        # Award/Gift only if it looks like a winning notice (phishing risk)
        \b(?:ödül|hediye).{0,20}(?:kazand[ıi]n[ıi]z|hesab[ıi]n[ıi]za\s+tan[ıi]mland[ıi])\b
    )
    """,
    re.VERBOSE,
)

# Transactional / account-lifecycle mail must survive the keyword blacklist.
# These are deliberately generic families (orders, invoices, payments, shipping,
# security, legal, school/government, jobs) rather than one-off brand words.
_TRANSACTIONAL_PATTERN = re.compile(
    r"""
    (?:
        # Order lifecycle: an order needs an identifier or a state change.
        \b(?:order|sipariş|bestellung|commande|pedido)\w*\b.{0,60}
        (?:\#|no\.?(?=\s|$)|number|numarası|nummer|num[ée]ro|
           confirm|received|shipped|deliver|cancel|process|status|complete|
           return|onay|al[ıi]nd[ıi]|kargoya|teslim|iptal|haz[ıi]rlan|tamamlan|
           best[äa]tigt|erhalten|versandt|geliefert|storniert|
           confirm[ée]e|exp[ée]di[ée]e|livr[ée]e|annul[ée]e|
           confirmado|enviado|entregado|cancelado)
        |
        # Purchase / order confirmation wording
        \b(?:thank(?:s|\s+you)\s+for\s+your\s+(?:purchase|order)|
           purchase\s+confirm|order\s+confirm|
           sipari[şs](?:iniz)?\s+(?:al[ıi]nd[ıi]|onayland[ıi])|
           al[ıi][şs]veri[şs](?:iniz)?\s+(?:tamamland[ıi]|onayland[ıi]))
        |
        # Invoices and receipts (any wording, including e-invoice/e-arşiv)
        \b(?:invoice|receipt|e-?invoice|e-?receipt|fatura|makbuz|e-?ar[şs]iv|
           rechnung|quittung|beleg|facture|re[çc]u|factura|recibo)\w*
        |
        # Payment events and account money movement
        \b(?:payment|[öo]deme|zahlung|paiement|pago)\w*\b.{0,80}
        (?:received|confirm|process|fail|declin|success|complete|
           tamamlan|al[ıi]nd[ıi]|onayland[ıi]|ba[şs]ar[ıi]s[ıi]z|ger[çc]ekle[şs]|
           erfolgreich|fehlgeschlagen|erhalten|eingegangen|verbucht|
           re[çc]u|effectu[ée]|recibido|realizado|rechazad)
        |
        \b(?:payment|[öo]deme|zahlung|paiement|pago)\w*\b.{0,40}
        (?:method|y[öo]ntem|methode|m[ée]thode|m[ée]todo).{0,60}
        (?:updated|changed|g[üu]ncellendi|ge[äa]ndert|modifi[ée]|actualiz|cambiad)
        |
        \b(?:payment|[öo]deme|zahlung|paiement|pago)\w*\b.{0,60}
        (?:due|reminder|overdue|failed|past\s+due|vade|hat[ıi]rlatma|gecik|
           f[äa]llig|mahnung|retard|échu|vencid|pendiente)
        |
        \b(?:charged|debited|credited|deposited|withdrawn|transferred|tahsil|tahsilat|
           [çc]ekildi|yatt[ıi]|aktar[ıi]ld[ıi]|havale|eft|
           abgebucht|abbuchung|lastschrift|gutgeschrieben|eingezahlt|
           [üu]berwiesen|[üu]berweisung|
           d[ée]bit[ée]|d[ée]bit|cr[ée]dit[ée]|d[ée]pos[ée]|vir[ée]|virement|
           cargado|cargo|abonado|depositado|transferido|transferencia)\b
        |
        \b(?:para\s+(?:[çc][ıi]k[ıi][şs][ıi]|giri[şs]i|transferi)|
           hesab[ıi]n[ıi]za.{0,40}(?:geldi|yat[ıi]r[ıi]ld[ıi])|
           hesab[ıi]n[ıi]zdan.{0,40}(?:[çc][ıi]kt[ıi]|[çc]ekildi))\b
        |
        \b(?:harcama|al[ıi][şs]veri[şs]|purchase|kauf|achat|compra)\b.{0,50}
        (?:bildirim|i[şs]lem|tutar|amount|betrag|montant|importe)
        |
        \b(?:transaction|i[şs]lem|transaktion|transacci[óo]n)\b.{0,60}
        (?:alert|notification|confirm|complete|approved|declined|failed|
           bildirim|onay|tamam|ba[şs]ar[ıi]s[ıi]z|benachrichtigung|best[äa]tigt|
           alerte|confirm[ée]|alerta|confirmad)
        |
        \b(?:statement|ekstre|kontoauszug|relev[ée]|extracto)\w*
        |
        \b(?:bill|fatura|rechnung|facture|factura)\w*\b.{0,50}
        (?:due|amount|total|ready|available|[öo]den|tutar|son\s+[öo]deme|
           f[äa]llig|betrag|montant|pagar|importe)
        |
        # Dues / membership-fee notices are account mail, not marketing.
        \b(?:aidat|dues|membership\s+fee|[üu]yelik\s+aidat[ıi]|cotisation)\w*
        |
        # Loyalty/reward credits are account notifications, not "earn points" ads.
        \b(?:bonus|reward|puan|points)\w*\b.{0,60}
        (?:hesab[ıi]n[ıi]za|account|tan[ıi]mland[ıi]|added|credited|earned|
           y[üu]klendi|i[şs]lendi)
        |
        # Refunds and returns
        \b(?:refund|return|iade|r[üu]ckerstattung|remboursement|reembolso|
           devoluci[óo]n)\w*\b.{0,50}
        (?:processed|approved|issued|received|complete|onay|tamam|yap[ıi]ld[ıi]|
           al[ıi]nd[ıi]|bearbeitet|effectu[ée]|procesado)
        |
        # Shipping and delivery events, tracking, address/date updates
        \b(?:tracking|takip)\s*(?:number|no|nummer|num[ée]ro|n[úu]mero)\b
        |
        \b(?:sendungsverfolgung|suivi\s+de\s+colis|seguimiento\s+de\s+env[íi]o)\b
        |
        \b(?:shipped|delivered|out\s+for\s+delivery|in\s+transit|on\s+its\s+way|
           kargoya\s+verildi|teslim\s+edildi|da[ğg][ıi]t[ıi]ma|yolda|g[öo]nderildi|
           versandt|geliefert|unterwegs|exp[ée]di[ée]|livr[ée]|en\s+transit|
           enviado|entregado|en\s+camino)\b
        |
        \b(?:shipment|delivery|kargo|teslimat|g[öo]nderi|lieferung|versand|
           livraison|colis|env[íi]o|entrega)\w*\b.{0,60}
        (?:update|status|address|date|scheduled|arriv|confirm|delay|fail|attempt|
           tomorrow|today|adres|tarih|yar[ıi]n|bug[üu]n|planland[ıi]|
           g[üu]ncellendi|gecik|zustellung|adresse|datum|livraison|
           direcci[óo]n|fecha|retraso|retard)
        |
        \b(?:paket|g[öo]nderi|kargo|package|parcel)\w*\b.{0,60}
        (?:[şs]ube|da[ğg][ıi]t[ıi]m|teslim|haz[ıi]r|pickup|waiting|collect|
           collection|abholung|retrait|recogida)
        |
        # Subscription renewal, price change, billing and plan changes
        \b(?:subscription|membership|plan|abonelik|[üu]yelik|abonnement|
           mitgliedschaft|suscripci[óo]n|membres[íi]a)\w*\b.{0,100}
        (?:renews|renewed|will\s+renew|auto-?renew|
           renewal\s+(?:confirm|date|notice|invoice|charge|receipt)|
           expire|expires|expiring|ending|trial\s+(?:ends|ending|expires)|
           charged|billing|payment\s+failed|ended|cancel|chang\w*|k[üu]ndigung|
           aboneli[ğg]iniz\s+iptal|aboneli[ğg]iniz\s+sona\s+erdi|
           abonelikten\s+[çc][ıi]kt[ıi]n[ıi]z|
           yenilendi|yenilenecek|otomatik|tahsil|sona\s+er|iptal|de[ğg]i[şs]\w*|
           prices?\s*(?:change|increase|rise|update|adjustment)|new\s+prices?|
           fiyat\w*\s*(?:de[ğg]i[şs]|art[ıi][şs]|art[ıi]yor|zamm|g[üu]ncellen)|
           verl[äa]ngert|preis\w*\s*(?:erh[öo]h|[äa]nder|anpass|steig)|
           renouvel|prix\w*\s*(?:augment|chang|modif)|
           renovad|precio\w*\s*(?:aument|cambi|actualiz))
        |
        \b(?:changement|modification|hausse)\s+(?:de|du)\s+tarifs?\b.{0,70}
        \b(?:abonnement|forfait)\b
        |
        # Appointments, bookings, reservations, tickets
        \b(?:recordatorio|confirmaci[óo]n|cambio)\s+de\s+(?:(?:la|tu)\s+)?cita\b
        |
        \b(?:appointment|randevu|termin|rendez-vous|cita|turno)\w*\b.{0,80}
        (?:confirm|scheduled|reminder|detail|reschedul|cancel|tomorrow|today|
           date|time|onay|olu[şs]tur|hat[ıi]rlat|detay|ertelen|iptal|
           yar[ıi]n|bug[üu]n|saat|tarih|best[äa]tig|gebucht|erinnerung|
           confirm[ée]|rappel|confirmada|recordatorio)
        |
        \b(?:booking|reservation|rezervasyon|buchung|r[ée]servation|reserva)\w*\b.{0,60}
        (?:confirm|detail|number|reference|tomorrow|today|date|time|onay|
           detay|numara|referans|yar[ıi]n|bug[üu]n|tarih|
           best[äa]tigt|confirm[ée]e|confirmada)
        |
        \b(?:ticket|bilet|e-?ticket|e-?bilet|boarding\s+pass)\w*\b.{0,60}
        (?:confirm|number|no|date|event|tomorrow|today|time|etkinlik|tarih|
           yar[ıi]n|bug[üu]n|numara|onay)
        |
        # Security: OTP, verification codes, password resets, new logins
        \b(?:otp|2fa|two[- ]factor|two[- ]step|iki\s+ad[ıi]ml[ıi]|
           iki\s+fakt[öo]rl[üu]|one[- ]time\s+(?:password|code)|tek\s+kullan[ıi]ml[ıi]k|
           einmalpasswort)\b
        |
        \b(?:verification|verifizier|v[ée]rification|verificaci[óo]n|security|
           sicherheit|confirmation|best[äa]tigung|log[- ]?in|sign[- ]?in|approval|do[ğg]rulama|
           g[üu]venlik|onay|giri[şs])\s*(?:code|kodu|kod|nummer|number)\w*
        |
        \b(?:c[óo]digo|code)\s+(?:de\s+)?(?:verificaci[óo]n|v[ée]rification|seguridad|s[ée]curit[ée])\b
        |
        \b(?:password|[şs]ifre|parola|passwort|mot\s+de\s+passe|contrase[ñn]a)\w*\b.{0,50}
        (?:reset|change|changed|expir\w*|updated|s[ıi]f[ıi]rla|de[ğg]i[şs]|
           yenile|zur[üu]cksetzen|ge[äa]ndert|r[ée]initialis|chang[ée]|
           restablecer|cambiar)
        |
        \b(?:new|unusual|suspicious|unauthorized)\s+
        (?:login|sign[- ]?in|device|activity)\b
        |
        \b(?:inicio\s+de\s+sesi[óo]n|connexion|conexi[óo]n)\b
        |
        \b(?:yeni\s+cihaz|yeni\s+oturum|[şs][üu]pheli\s+(?:i[şs]lem|giri[şs]|etkinlik)|
           giri[şs]\s+yap[ıi]ld[ıi]|oturum\s+a[çc][ıi]ld[ıi])
        |
        \b(?:neue\s+anmeldung|neues\s+ger[äa]t|verd[äa]chtige|
           nouvelle\s+connexion|nouvel\s+appareil|suspect|
           nuevo\s+inicio|nuevo\s+dispositivo|sospechos)\w*
        |
        \b(?:security\s+alert|account\s+alert|account\s+(?:locked|disabled|
           suspended)|hesap\s+uyar[ıi]s[ıi]|g[üu]venlik\s+uyar[ıi]s[ıi]|
           sicherheitswarnung|alerte\s+de\s+s[ée]curit[ée]|
           alerta\s+de\s+seguridad)\b
        |
        \b(?:do[ğg]rula|verify)\w*\b.{0,30}
        (?:email|e-posta|account|hesap|address|adres)\b
        |
        \b(?:verification|do[ğg]rulama|onay)\s*(?:link|ba[ğg]lant[ıi]|e-?posta|email)\w*
        |
        \b(?:email|e-?posta|account|hesap)\s+
        (?:verification|do[ğg]rulama|confirmation|onay)\w*
        |
        \b(?:card|kart)\w*\b.{0,40}
        (?:expir|sona\s+er|bitiyor|yenilen)\w*
        |
        # Account settings / unsubscribe confirmations
        \b(?:preferences|settings|ayarlar|tercihler)\w*\b.{0,40}
        (?:updated|changed|saved|g[üu]ncellendi|kaydedildi|de[ğg]i[şs]ti)
        |
        \b(?:unsubscribed\s+successfully|successfully\s+unsubscribed|
           unsubscribe\s+success|you\s+have\s+unsubscribed|
           abonelikten\s+[çc][ıi]kt[ıi]n[ıi]z)\b
        |
        \b(?:unsubscribe|abonelikten\s+[çc][ıi]k\w*)\s+
        (?:request|talebi\w*)\b.{0,40}
        (?:processed|received|complete|confirmed|al[ıi]nd[ıi]|tamamlan|onaylan)
        |
        # Account and service notices seen on a real mailbox (verb-first password
        # phrasing, sign-up confirmation, quota, deletion and expiry warnings)
        \b(?:reset|recover|change|set)\s+(?:your\s+|a\s+new\s+)?(?:\w+\s+)?password\b
        |
        \b(?:[şs]ifre|parola)\s*(?:talebi|iste[ğg]i|s[ıi]f[ıi]rlama)\w*
        |
        \byeni\s+(?:[şs]ifre|parola)\w*|\b(?:[şs]ifreniz|parolan[ıi]z)\b
        |
        \bgiri[şs]in(?:i|izi)?\s+do[ğg]rula\w*|\byeni\s+konumdan\b
        |
        \b(?:confirm|activate|verify)\s+(?:your\s+)?(?:\w+\s+)?(?:account|e-?mail)\b
        |
        \bone\s+more\s+step\b
        |
        \b(?:[üu]yelik|hesap|hesab[ıi]n[ıi]z[ıi]?)\s+(?:onay|aktivasyon|aktifle[şs]tir|etkinle[şs]tir)\w*
        |
        \baccount\s+activation\b
        |
        \b(?:iade\s+talebi\w*|return\s+request)\b
        |
        \bdepolama\s+(?:alan[ıi]|s[ıi]n[ıi]r[ıi]|kotas[ıi])\w*.{0,40}(?:dol|a[şs]t|a[şs][ıi]ld|bit|t[üu]ken)
        |
        \b(?:storage\s+(?:is\s+)?(?:almost\s+)?(?:full|limit|quota)|out\s+of\s+storage)\b
        |
        \b(?:reached|exceeded)\s+your\b.{0,30}\b(?:limit|quota)\b
        |
        \bkota\w*\s+(?:doldu|a[şs][ıi]ld[ıi])
        |
        \baction\s+(?:required|needed)\b
        |
        \b(?:was|has\s+been|will\s+be)\s+(?:deleted|removed|suspended|deactivated)\b
        |
        \b(?:sunucu|hesap|hesab[ıi]n[ıi]z|dosya)\w*\s+(?:silme|silinecek|silindi|silinmek)\w*
        |
        \b(?:ba[ğg]lant\w*|dosya\w*)\b.{0,40}\bs[üu]resi\b.{0,30}\bdol\w*
        |
        \b(?:link|file|transfer)\b.{0,30}\b(?:expires|expiring|will\s+expire)\b
        |
        \btransfer\s+ba[ğg]lant[ıi]\w*.{0,30}olu[şs]turul\w*
        |
        \bplan[ıi]n?[ıi]?\s+etkinle[şs]tir(?:di|ild)\w*|\bpremium\s+[üu]yesisiniz\b
        |
        \b[üu]yeli[ğg]in(?:iz)?(?:le)?\s+(?:ilgili|hakk[ıi]nda)\b
        |
        \b[çc]ocu[ğg]\w*\s+cihaz\w*|\byour\s+child(?:'s|’s)?\s+(?:device|account)\b
        |
        # Someone sent this recipient a message
        \b(?:bir\s+)?mesaj\s+g[öo]nderdi\b|\bsent\s+you\s+a\s+(?:new\s+)?(?:direct\s+)?message\b
        |
        # Legal, policy and contract notices
        \b(?:new|updated|revised)\s+community\s+guidelines\b
        |
        \b(?:terms(?:\s+of\s+(?:service|use))?|privacy(?:\s+policy)?|
           polic(?:y|ies)|agreement|conditions|legal|kvkk|gdpr|datenschutz|
           nutzungsbedingungen|agb|vertrag|contract|confidentialit[ée]|
           pol[íi]tica|privacidad|t[ée]rminos)\b.{0,100}
        (?:update|updated|change|changed|notice|effective|new\s+version|
           g[üu]ncellen|de[ğg]i[şs]|de[ğg]i[şs]iklik|y[üu]r[üu]rl[üu]k|
           bilgilendirme|aktualisiert|ge[äa]ndert|mis\s+[àa]\s+jour|
           modifi[ée]|actualiz|cambiad)
        |
        \b(?:terms\s+of\s+service|terms\s+and\s+conditions|privacy\s+policy|
           kullan[ıi]m\s+ko[şs]ullar[ıi]|gizlilik\s+politikas[ıi]|
           ayd[ıi]nlatma\s+metni|s[öo]zle[şs]me)\b
        |
        # School, university, government and official notices
        \b(?:transcript|student|[öo][ğg]renci|okul|[üu]niversite|school|
           university|tuition|har[çc]|diploma|mezuniyet|semester|
           immatrikulation|studium|pr[üu]fung|schule|universit[äa]t|zeugnis|
           inscription|universit[ée]|[ée]tudiant|examen|matr[íi]cula|
           universidad|estudiante)\w*
        |
        \b(?:kay[ıi]t|registration|enrol(?:l)?ment)\w*\b.{0,50}
        (?:tamamlan|onaylan|yenilen|silin|a[çc][ıi]l|ba[şs]la|
           sonu[çc]|not|a[çc][ıi]kla|iptal|tarih|confirm|complete|result|grade)
        |
        \b(?:s[ıi]nav|exam)\w*\s+(?:sonu[çc]|not|result|grade|score|date|tarih)
        |
        \b(?:tax|vergi|beyanname|government|gobierno|gouvernement|
           beh[öo]rde|steuer|imp[ôo]t|impuesto|e-devlet|social\s+security|
           sosyal\s+g[üu]venlik|residence\s+permit|oturum\s+izni)\w*
        |
        \b(?:official\s+(?:notice|letter)|resmi\s+(?:bildirim|yaz[ıi]|evrak))\b
        |
        \b(?:belediye|municipality|mairie|ayuntamiento)\w*\b.{0,60}
        (?:vergi|ceza|[öo]deme|resmi|bildirim|i[şs]lem|ba[şs]vuru|ruhsat|
           emlak|notice|tax|payment|official)
        |
        # Job applications and interview / offer correspondence
        \b(?:job|application|ba[şs]vuru|bewerbung|candidature|solicitud)\w*\b.{0,80}
        (?:received|review|interview|status|position|offer|reject|accept|
           de[ğg]erlendir|m[üu]lakat|sonu[çc]|kabul|red|eingang|einladung|
           entretien|re[çc]u|entrevista|recibida)
        |
        \b(?:interview|m[üu]lakat|vorstellungsgespr[äa]ch|entretien|entrevista)\b
        |
        # Medical results, prescriptions and health records
        \b(?:lab(?:oratory)?\s+(?:results?|reports?)|test\s+results?|
           tahlil\s+sonu[çc]|kan\s+tahlili|laboratuvar|re[çc]ete|receta|
           prescription|ordonnance|arztbrief|befund|impf|arzt|krankenhaus|
           r[ée]sultats?\s+d'analyses|resultados?\s+de\s+(?:laboratorio|an[áa]lisis)|
           medical\s+record|health\s+record|hasta\s+portal[ıi])\w*
    )
    """,
    re.VERBOSE,
)

# Generic marketing/footer words are weak evidence on their own. If one of these
# is the only blacklist hit and the mail reads like personal correspondence, keep
# it. Real campaigns contain several strong signals and are still deleted.
_WEAK_JUNK_TOKENS = frozenset(
    {
        "deal",
        "sale",
        "offer",
        "discount",
        "% off",
        "on sale",
        "clearance",
        "promotion",
        "promo",
        "rabatt",
        "angebot",
        "günstig",
        "descuento",
        "oferta",
        "compra",
        "réduction",
        "reduction",
        "offre",
        "soldes",
        "promotional",
        "promotional email",
        "campaign",
        "kampanya",
        "indirim",
        "kupon",
        "coupon",
        "preview",
        "free",
        "marketing",
        "no-reply",
        "noreply",
        "do not reply",
        "please do not reply",
        "cevaplamayınız",
        "yanıtlamayınız",
        "bu e-postayı otomatik",
        "bu epostayi otomatik",
        "otomatik gönderilmiştir",
        "sent automatically",
        "this email was sent automatically",
        "unsubscribe",
        "unsubscribe from this list",
        "unsubscribe here",
        "click here to unsubscribe",
        "one-click unsubscribe",
        "list-unsubscribe",
        "opt out",
        "opt-out",
        "manage preferences",
        "manage your preferences",
        "update your preferences",
        "email preferences",
        "eposta tercihleri",
        "tercihleri yönet",
        "tercihlerinizi yönetin",
        "notification settings",
        "bildirim ayarları",
        "email settings",
        "e-posta ayarları",
        "communication settings",
        "iletişim ayarları",
        "view in browser",
        "view this email in your browser",
        "tarayıcıda görüntüle",
        "if you can't view this email",
        "e-posta görüntülenemiyorsa",
        "confirmation",
        "tracking",
        "ticket",
        "bilet",
        "seni bekliyor",
        "sizi bekliyor",
        "spending insights",
        "toplam harcama",
    }
)

_PERSONAL_PATTERN = re.compile(
    r"""
    (?:
        # Direct personal greeting or conversational markers
        \b(?:hi|hey|hello|dear|merhaba|selam|hallo|liebe[rn]?|hola|salut|bonjour)\b
        |
        \b(?:let'?s|meet|dinner|lunch|coffee|weekend|call\s+me|see\s+you|
           catch\s+up|want\s+to|want\s+(?:it|one|anything)|interested|
           join\s+me|shall\s+we|wanna|do\s+you|did\s+you|have\s+you|
           are\s+you|can\s+you|bulu[şs]al[ıi]m|g[öo]r[üu][şs][üu]r[üu]z|
           haber\s+ver|m[üu]sait|ak[şs]am|yar[ıi]n|gelir\s+misin|
           ister\s+misin|kat[ıi]l[ıi]r\s+m[ıi]s[ıi]n|var\s+m[ıi]s[ıi]n|
           gidelim\s+mi|ne\s+dersin|g[öo]rd[üu]n\s+m[üu]|treffen|kaffee|
           wochenende|hast\s+du|wei[ßs]t\s+du|kennst\s+du|wollen\s+wir|
           lust\s+auf|kommst\s+du|gehen\s+wir|quedamos|cena|comer|viste|
           quieres|vamos|d[ée]jeuner|d[îi]ner|week-end|on\s+se\s+voit|
           tu\s+as\s+vu|tu\s+viens|[çc]a\s+te\s+dit)\b
        |
        # First-person / direct-addressee pronouns
        \b(?:i|my|me|ben|benim|bana|sen|sana|senin|sizi|sizin|ich|mir|
           je|yo|nosotros)\b
    )
    """,
    re.VERBOSE,
)

_STRONG_PROMO_PATTERN = re.compile(
    r"""
    (?:
        (?:code|kodu)\s*[:#]?\s*[a-z0-9]{4,}|
        (?:shop|buy|order|subscribe|sign\s+up)\s+now|
        hemen\s+(?:al|sat[ıi]n\s+al|sipari[şs]\s+ver|kaydol|ba[şs]la)|
        sepete\s+ekle|add\s+to\s+cart|in\s+den\s+warenkorb|
        son\s+\d+\s+(?:g[üu]n|saat)|limited\s+time|only\s+\d+\s+(?:hours|days)|
        \d+\s*al\s+\d+\s*[öo]de|\d+\s*alana\s+\d+\s*bedava|
        free\s+shipping|[üu]cretsiz\s+kargo|kargo\s+bedava|
        click\s+here\s+to\s+(?:shop|buy|save)|ka[çc][ıi]rmay[ıi]n|
        f[ıi]rsat[ıi]\s+ka[çc][ıi]rma|stoklar\s+(?:s[ıi]n[ıi]rl[ıi]|t[üu]ken)|
        (?:sana|size|senin|sizin)\s+(?:[öo]zel|i[çc]in)|
        seni\s+bekliyor|sizi\s+bekliyor|bug[üu]ne\s+[öo]zel|
        sadece\s+bug[üu]n|son\s+[şs]ans|
        nur\s+f[üu]r\s+dich|exklusiv\s+f[üu]r\s+dich|
        solo\s+para\s+ti|s[óo]lo\s+para\s+ti|
        rien\s+que\s+pour\s+toi|exclusivement\s+pour\s+toi|
        jetzt\s+kaufen|compra\s+ahora|achetez\s+maintenant|
        (?:soldes|rebajas|ausverkauf)\b
    )
    """,
    re.VERBOSE,
)

# Institutional senders are overwhelmingly transactional (school, government,
# municipal, military). Keep them even if a promo word appears in the body.
_INSTITUTIONAL_SENDER_PATTERN = re.compile(
    r"@[a-z0-9.-]+\.(?:gov|edu|mil|k12)(?:\.[a-z]{2})?\b"
)

# A .gov/.edu sender is not enough on its own: statistical releases and event
# digests also come from public bodies. Require an official/administrative
# signal in the message before keeping it for the sender alone.
_OFFICIAL_SIGNAL_PATTERN = re.compile(
    r"""
    \b(?:notice|notification|official|resmi|bildirim|vergi|tax|beyanname|
       [öo]deme|payment|ba[şs]vuru|application|kay[ıi]t|enrol?ment|
       transcript|appointment|randevu|invoice|fatura|security|g[üu]venlik|
       password|[şs]ifre|ceza|ruhsat|emlak|social\s+security|
       sosyal\s+g[üu]venlik)\w*
    """,
    re.VERBOSE,
)


def _search_text(text: str) -> str:
    """Fold Turkish dotless ı to i for rule matching.

    ``_normalize`` maps uppercase ``I`` to ``ı`` (correct for Turkish), which
    makes English words such as ``Invoice`` become ``ınvoice``. Folding only for
    the preservation rules lets them catch both spellings without changing the
    keyword lists or the decision/reason contract.
    """
    return text.replace("ı", "i")


def _normalize(text: str | None) -> str:
    """Lowercase with explicit Turkish dotted-İ and dotless-I mapping."""
    if not text:
        return ""
    # "I" harfinin "i" yerine "ı" olmasına ve "İ" harfinin "i" olmasına dikkat ediyoruz.
    return text.replace("İ", "i").replace("I", "ı").lower()


def extract_fast_category(reason: str) -> str:
    """Extracts the category from a reason string formatted as 'heuristic:category:token'"""
    # Non-heuristic reasons don't have a category (return empty string)
    if not reason.startswith("heuristic:"):
        return ""
    # Expecting format: heuristic:category:token
    parts = reason.split(":", 2)
    if len(parts) == 3:
        return parts[1]
    # No category provided
    return "uncategorized"


def fast_analyze(meta: MailMeta) -> ScanResult:
    """
    Tier-1 heuristic analysis using pre-compiled regex patterns.
    Optimized for short-circuit evaluation and safe attachment handling.
    """
    
    # 1. Eklenti (Attachment) Koruması (En hızlı çıkış noktası)
    if meta.has_attachment:
        return ScanResult(mail=meta, decision="TUT", reason="has_attachment")

    # 2. Öncelikli Normalizasyon (Header Seviyesi)
    # Bellek tahsisini geciktirmek için önce sadece başlıkları işliyoruz.
    subject_text = _normalize(meta.subject)
    sender_text = _normalize(meta.sender)
    header_text = f"{subject_text} {sender_text}"

    # Referansı yerel değişkene alıyoruz ki lookup hızı artsın
    # Prefer module-level patched patterns (tests) and fall back to keyword_manager.
    wl_pattern = globals().get("WHITELIST_PATTERN")
    if wl_pattern is None:
        wl_pattern = keyword_manager.whitelist_pattern
    junk_pattern = globals().get("JUNK_PATTERN")
    if junk_pattern is None:
        junk_pattern = keyword_manager.junk_pattern

    # 3. Whitelist Kontrolü (Önce sadece Header'da)
    if wl_pattern:
        match = wl_pattern.search(header_text)
        if match:
            return ScanResult(mail=meta, decision="TUT", reason=f"whitelist:{match.group()}")

    # 4. Body Normalizasyonu (Header'dan whitelist geçilemezse çalışır)
    body_text = _normalize(meta.body_preview)
    
    # Whitelist fallback (Body Kontrolü)
    if wl_pattern:
        match = wl_pattern.search(body_text)
        if match:
            return ScanResult(mail=meta, decision="TUT", reason=f"whitelist:{match.group()}")

    full_text = f"{header_text} {body_text}"
    guard_text = _search_text(full_text)

    # 5. Phishing ve Safe-Guard Kontrolü
    safe_match = _ALWAYS_KEEP_PATTERN.search(guard_text)
    if safe_match:
        return ScanResult(mail=meta, decision="TUT", reason=f"safe-guard:{safe_match.group()}")

    # 5b. Transactional / account-lifecycle koruması.
    # Reklam kelimeleri faturalarda, kargo bildirimlerinde ve banka
    # hareketlerinde de geçebilir; bunları silmek yerine koruyoruz.
    if _TRANSACTIONAL_PATTERN.search(guard_text):
        return ScanResult(mail=meta, decision="TUT", reason="safe-guard:transactional")

    # 5c. Resmî / eğitim gönderenleri (gov, edu, mil, k12) resmî bir sinyal
    # varsa koru; bülten ve istatistik duyuruları silinebilir kalmalı.
    if (
        _INSTITUTIONAL_SENDER_PATTERN.search(_search_text(sender_text))
        and _OFFICIAL_SIGNAL_PATTERN.search(guard_text)
    ):
        return ScanResult(mail=meta, decision="TUT", reason="safe-guard:institutional-sender")

    # 6. Junk / Spam Kontrolü (Gönderici Hariç - Yalnızca Konu ve İçerik)
    if junk_pattern:
        content_text = f"{subject_text} {body_text}"
        match = junk_pattern.search(content_text)
        if match:
            matched_token = match.group()
            # Zayıf/genel reklam kelimeleri tek başına kişisel yazışmayı
            # silmemeli: "indirimden bahsettim" bir arkadaş mailidir.
            if matched_token in _WEAK_JUNK_TOKENS:
                personal_text = _search_text(f"{header_text} {body_text}")
                if _PERSONAL_PATTERN.search(personal_text) and not _STRONG_PROMO_PATTERN.search(personal_text):
                    return ScanResult(mail=meta, decision="TUT", reason="safe-guard:personal")
            # Dinamik kategori haritasından token'ın kategorisini çekiyoruz
            category = keyword_manager.get_category_for_match(matched_token)
            return ScanResult(mail=meta, decision="SIL", reason=f"heuristic:{category}:{matched_token}")

    # 7. Varsayılan (Eşleşme Yok)
    return ScanResult(mail=meta, decision="TUT", reason="no match")