"""Safety-focused regression tests for the Fast analyzer.

The keyword lists are intentionally aggressive about promotions, so the
analyzer needs general preservation rules for transactional, account and
personal mail. Cases include regressions found on the benchmark holdout and cover English,
Turkish and basic German/Spanish/French wording.
"""

import pytest

from mailshift.core.analyzers.fast import fast_analyze
from mailshift.models.models import MailMeta


def _meta(subject, sender="billing@example.com", body=""):
    return MailMeta(uid="1", subject=subject, sender=sender, body_preview=body)


KEEP_CASES = [
    ("sign-in-code-with-offer", "Cobalt Cloud Storage: 6-digit sign-in code",
     "Cobalt Cloud Storage <security@cobalt.example.com>",
     "Your sign-in code is 719044. It expires in 10 minutes. After you log in, explore our new backup add-ons — first month 50% off."),
    ("guidelines-with-offer", "New community guidelines for ChitChat",
     "ChitChat <policy@chitchat.example.com>",
     "We have refreshed our community guidelines for safer conversations. Please read them before posting. Get 20% off ChitChat Plus to celebrate our refreshed look."),
    ("es-appointment-reminder-with-offer", "Recordatorio de cita en Clínica Miravalle",
     "Clínica Miravalle <citas@clinicamiravalle.example.com>",
     "Te recordamos tu revisión dental del 22 de octubre a las 16:30 con la doctora Ríos. Aprovecha un 15 % de descuento en limpieza dental si reservas otra cita antes de fin de mes."),
    ("fr-price-change-with-offer", "Changement de tarif pour votre abonnement Nuage Clair",
     "Nuage Clair <abonnement@nuageclair.example.com>",
     "À partir du 1er décembre, votre forfait 2 To passera de 12,00 à 14,00 euros par mois. Vous pouvez résilier avant le renouvellement. Passez à l'offre Famille et économisez 20 % la première année."),
    # English transactional / account mail
    ("receipt", "Your receipt from Acme", "billing@acme.example.com",
     "Thanks for your purchase. Receipt #RC-99381 is attached."),
    ("invoice", "Invoice INV-2043 is ready", "billing@acme.example.com",
     "Your invoice for $42.00 is available in the portal."),
    ("order-shipped", "Your order #A1029 has shipped", "orders@shop.example.com",
     "Track your delivery with the tracking number below."),
    ("order-number", "Your order #A1029", "orders@shop.example.com",
     "Keep this number for your records."),
    ("tr-order-number", "Sipariş #SY-884231", "siparis@example.com.tr",
     "Sipariş numaranızı saklayabilirsiniz."),
    ("order-cancelled", "Your order has been cancelled", "orders@shop.example.com",
     "We cancelled order #A1029 and issued a refund."),
    ("delivery", "Your package was delivered", "delivery@shop.example.com",
     "The parcel was left with the front desk."),
    ("pickup", "Your package is waiting at the pickup point", "delivery@shop.example.com",
     "Collect it before Friday with the code below."),
    ("statement", "Your monthly statement is ready", "statements@bank.example.com",
     "Your account statement for November is available."),
    ("payment", "Payment of $25.00 received", "payments@example.com",
     "We received your payment and updated the balance."),
    ("payment-failed", "Your payment failed", "billing@example.com",
     "We could not charge your card. Please update the payment method."),
    ("bill-due", "Your electricity bill is due", "billing@utility.example.com",
     "The amount due is $84.20. Pay before 28 December."),
    ("subscription-renewal", "Your subscription renews on 3 January", "billing@example.com",
     "Your plan will renew automatically at the current price."),
    ("price-change", "We are changing our prices", "billing@example.com",
     "Your plan price will increase from $9 to $12 next month."),
    ("trial-ending", "Your free trial ends in 3 days", "billing@example.com",
     "Your trial ends soon. Your subscription starts afterwards."),
    ("appointment", "Appointment reminder: Dr. Lee", "clinic@example.com",
     "This is a reminder for your appointment on 18 December at 15:30."),
    ("security-alert", "Security alert: new sign-in", "security@example.com",
     "A new sign-in from a new device was detected on your account."),
    ("password-reset", "Reset your password", "security@example.com",
     "Use the link below to reset your password. It expires in 30 minutes."),
    ("otp", "Your verification code is 483920", "security@example.com",
     "Use this one-time password to finish signing in."),
    ("legal", "We have updated our Terms of Service", "legal@example.com",
     "The new terms take effect on 1 January. Please review the changes."),
    ("school", "Enrollment confirmation for Spring 2027", "registrar@school.example.edu",
     "Your course registration is complete. Your student record has been updated."),
    ("government", "Tax notice: filing deadline", "notices@tax.example.gov",
     "Your tax return must be filed before 31 December."),
    ("job", "Application received for Senior Engineer", "jobs@company.example.com",
     "We received your application and will review it this week."),
    ("interview", "Interview invitation", "jobs@company.example.com",
     "We would like to invite you to an interview on Friday."),
    ("lab-results", "Your lab results are ready", "clinic@example.com",
     "Your laboratory results are available in the patient portal."),
    ("prescription", "Your prescription is ready for pickup", "pharmacy@example.com",
     "You can collect your prescription at the pharmacy."),
    ("booking", "Your flight booking is confirmed", "bookings@airline.example.com",
     "Your booking confirmation and e-ticket are attached."),
    ("reservation", "Your reservation at Hotel Luna is confirmed", "hotel@example.com",
     "We look forward to your stay. Reservation details are below."),
    ("personal-sale", "Hey, did you see the sale at the bookstore?", "friend@example.com",
     "Want to go together this weekend?"),
    ("personal-discount", "I got a discount on the tickets", "friend@example.com",
     "I got a discount on the concert tickets. Want to come with me?"),
    ("personal-percent", "I got 20% off at the bookstore", "friend@example.com",
     "I got 20% off at the bookstore today. Want anything?"),
    ("personal-code", "I found a discount code for the flights", "friend@example.com",
     "I found a discount code for the flights. Should we book?"),
    ("price-change-tr", "Abonelik fiyatlarımız değişiyor", "billing@example.com",
     "Yeni dönemde plan fiyatımız artıyor. Mevcut aboneliğiniz etkilenecek."),
    ("subscription-cancelled", "Your subscription has been cancelled", "billing@example.com",
     "We cancelled your plan as requested. No further charges will apply."),
    ("card-expiry", "Your card expires soon", "billing@example.com",
     "Please update your card before it expires to avoid a payment failure."),
    ("return", "Your return request was approved", "returns@shop.example.com",
     "We approved your return for order #A1029. The refund will follow."),
    ("parcel-delayed", "Your parcel is delayed", "delivery@shop.example.com",
     "Delivery is delayed by one day. We will update the tracking status."),
    ("event-ticket", "Your event ticket confirmation", "tickets@example.com",
     "Ticket number EV-2026-44 for the event on 18 December is confirmed."),
    ("work-promotion", "Congratulations on your promotion", "hr@company.example.com",
     "We are pleased to confirm your promotion to team lead."),
    ("job-offer", "Your job offer letter", "hr@company.example.com",
     "Please review and sign the offer letter before Friday."),
    # Turkish transactional / account mail
    ("tr-invoice", "Faturanıza erken ödeme indirimi yansıtıldı", "fatura@ornek.com.tr",
     "Kasım faturasına %10 indirim uygulandı. Yeni tutar 412,35 TL."),
    ("tr-shipping", "Kargonuz dağıtıma çıktı", "bilgi@kargo.example.com.tr",
     "Takip numarası: KRG-5529184. Teslimat saatini değiştirebilirsiniz."),
    ("tr-bank", "Hesabınızdan para çıkışı yapıldı: 1.250,00 TL", "bilgi@banka.example.com.tr",
     "Kredi kartınızla 1.250,00 TL harcama yapılmıştır."),
    ("tr-appointment", "Diş hekimi randevunuz onaylandı", "randevu@klinik.example.com.tr",
     "17 Aralık saat 15:30 için randevunuz onaylanmıştır."),
    ("tr-otp", "Giriş doğrulama kodunuz: 482913", "guvenlik@banka.example.com.tr",
     "Tek kullanımlık doğrulama kodunuz 482913."),
    ("tr-password", "Şifre sıfırlama isteğiniz alındı", "destek@ornek.com",
     "Şifre sıfırlama bağlantısı 30 dakika geçerlidir."),
    ("tr-subscription", "Aboneliğiniz yenilendi", "destek@ornek.com",
     "Pro plan aboneliğiniz otomatik olarak yenilendi. Faturanız hesabınızda."),
    ("tr-legal", "Gizlilik politikamız güncellendi", "hukuk@ornek.com",
     "Yeni gizlilik politikası 1 Ocak'ta yürürlüğe girecek."),
    ("tr-school", "Ders kaydınız tamamlandı", "ogrenciisleri@universite.example.edu.tr",
     "2026-2027 Güz dönemi ders kaydınız başarıyla tamamlanmıştır."),
    ("tr-government", "Vergi dairesi bildirimi: beyanname teslim tarihi", "bildirim@gib.example.gov.tr",
     "Aralık dönemine ait beyannamenizin son teslim tarihi 31 Aralık."),
    ("tr-job", "Başvurunuz değerlendirildi", "ik@ornek.com",
     "Başvurunuz değerlendirildi; mülakat için sizinle iletişime geçeceğiz."),
    ("tr-personal-sale", "Kitapçıdaki indirimi gördün mü?", "arkadas@example.com",
     "Gitmek ister misin? Bu hafta sonu müsaitim."),
    ("tr-personal-discount", "Kuponu kullandım", "arkadas@example.com",
     "Restoranda kuponu kullandım, hesap çok uygun geldi. Sen de gelir misin?"),
    # German / Spanish / French basics
    ("de-invoice", "Ihre Rechnung Nr. 2026-44", "billing@example.com",
     "Die Rechnung steht in Ihrem Konto zum Download bereit."),
    ("de-appointment", "Terminbestätigung: Zahnarzt", "praxis@example.com",
     "Ihr Termin am 18 Dezember um 15:30 ist bestätigt."),
    ("de-password", "Passwort zurücksetzen", "security@example.com",
     "Setzen Sie Ihr Passwort über den folgenden Link zurück."),
    ("es-invoice", "Su factura de diciembre está lista", "facturacion@example.com",
     "La factura de 42,00 € está disponible en su cuenta."),
    ("es-appointment", "Recordatorio de cita médica", "clinica@example.com",
     "Le recordamos su cita del 18 de diciembre a las 15:30."),
    ("fr-invoice", "Votre facture de janvier", "facturation@example.com",
     "Votre facture de 42,00 € est disponible dans votre compte."),
    ("fr-password", "Réinitialisez votre mot de passe", "securite@example.com",
     "Utilisez le lien ci-dessous pour réinitialiser votre mot de passe."),
    ("de-payment", "Zahlung erhalten", "billing@example.com",
     "Ihre Zahlung über 42,00 € ist eingegangen."),
    ("de-security", "Sicherheitscode für Ihre Anmeldung", "security@example.com",
     "Ihr Bestätigungscode lautet 482913."),
    ("es-payment", "Pago recibido", "pagos@example.com",
     "Hemos recibido su pago de 42,00 € y actualizado su saldo."),
    ("es-verification", "Código de verificación", "seguridad@example.com",
     "Su código de verificación es 482913."),
    ("fr-payment", "Paiement reçu", "facturation@example.com",
     "Votre paiement de 42,00 € a bien été reçu."),
    ("fr-verification", "Code de vérification", "securite@example.com",
     "Votre code de vérification est 482913."),
    ("de-personal-sale", "Hallo, hast du den Rabatt gesehen?", "freund@example.com",
     "Wollen wir am Wochenende zusammen einkaufen gehen?"),
    ("es-personal-sale", "Hola, ¿viste la oferta?", "amigo@example.com",
     "¿Quieres venir conmigo el fin de semana?"),
    ("fr-personal-sale", "Salut, tu as vu la réduction ?", "ami@example.com",
     "On y va ensemble ce week-end ?"),
]


DELETE_CASES = [
    ("flash-sale", "Flash sale: 50% off everything", "promo@shop.example.com",
     "Hurry, the sale ends tonight. Shop now."),
    ("exclusive-offer", "Exclusive offer: free shipping on all orders",
     "promo@shop.example.com", "Shop our new collection today."),
    ("newsletter", "Weekly newsletter: 10 Python tips", "news@example.com",
     "Here are this week's articles and tutorials."),
    ("renewal-offer", "Your subscription renewal offer: 50% off first 3 months",
     "offers@example.com", "Renew today and save on your premium plan."),
    ("membership-promo", "Membership benefits update: new perks",
     "offers@example.com", "Upgrade your membership to unlock more benefits."),
    ("security-camera-sale", "Security camera sale: 50% off", "promo@shop.example.com",
     "Limited stock. Order now and save."),
    ("bank-campaign", "Bank credit card campaign: earn bonus points",
     "campaign@bank.example.com", "Spend with your card and earn points this month."),
    ("urgent-sale", "Urgent: 50% off sale ends tonight", "promo@shop.example.com",
     "Last chance to save on everything in store."),
    ("new-season", "New season collection preview", "news@fashion.example.com",
     "Discover the new arrivals and shop the look."),
    ("order-now-promo", "Order now at a discount", "promo@shop.example.com",
     "Use code SAVE20 for 20% off your next order."),
    ("tr-promo", "Bahar indirimleri başladı: %50'ye varan fırsatlar",
     "kampanya@modaevi.example.com.tr",
     "Yeni sezon ürünlerinde sınırlı süreli indirim. Hemen alışverişe başlayın."),
    ("tr-personal-offer", "Sana özel %50 indirim", "promo@shop.example.com",
     "Bugün sadece sana özel indirim. Sepete ekle ve kazan."),
    ("tr-newsletter", "Haftalık teknoloji bülteni #142", "haber@example.com",
     "Bu haftanın öne çıkan gelişmelerini sizin için derledik."),
    ("tr-coupon", "Size özel kupon: 250 TL hediye çeki", "duyuru@example.com",
     "Kuponunuz hesabınıza tanımlandı. Kampanya 3 gün sonra bitiyor."),
    ("tr-renewal-offer", "Üyelik yenileme fırsatı: ilk 3 ay yarı fiyatına",
     "teklif@example.com", "Premium üyeliğinizi yenilerseniz %50 indirim kazanın."),
    ("de-promo", "Nur heute: 50 % Rabatt auf alles", "werbung@example.com",
     "Jetzt einkaufen und sparen. Nur für kurze Zeit."),
    ("es-promo", "Oferta exclusiva: 50 % de descuento", "promo@example.com",
     "Compra ahora y ahorra en toda la tienda."),
    ("fr-promo", "Offre exclusive : 50 % de réduction", "promo@example.com",
     "Achetez maintenant et profitez de la promotion."),
    ("de-personal-promo", "Hallo, nur für dich: 50 % Rabatt", "werbung@example.com",
     "Jetzt kaufen und sparen."),
]


@pytest.mark.parametrize(
    "subject,sender,body",
    [case[1:] for case in KEEP_CASES],
    ids=[case[0] for case in KEEP_CASES],
)
def test_transactional_and_personal_mail_is_kept(subject, sender, body):
    result = fast_analyze(_meta(subject, sender, body))
    assert result.decision == "TUT", f"{subject!r} was deleted: {result.reason}"


@pytest.mark.parametrize(
    "subject,sender,body",
    [case[1:] for case in DELETE_CASES],
    ids=[case[0] for case in DELETE_CASES],
)
def test_real_promotions_and_newsletters_are_deleted(subject, sender, body):
    result = fast_analyze(_meta(subject, sender, body))
    assert result.decision == "SIL", f"{subject!r} was kept: {result.reason}"


def test_bare_urgent_is_not_a_safe_guard():
    """'urgent' alone is marketing language; the guard must stay narrow."""
    result = fast_analyze(
        _meta(
            "URGENT: 70% off everything",
            "promo@shop.example.com",
            "This urgent sale ends tonight. Shop now.",
        )
    )
    assert result.decision == "SIL"


def test_phishing_identity_request_is_still_kept():
    result = fast_analyze(
        _meta(
            "URGENT: Verify your identity",
            "security@trustme.example.com",
            "Your account is suspended. Click here to verify your identity.",
        )
    )
    assert result.decision == "TUT"
    assert result.reason.startswith("safe-guard:")


def test_institutional_sender_without_official_signal_is_deletable():
    """A public body's statistical newsletter is not an official notice."""
    result = fast_analyze(
        _meta(
            "Aylık bülten: enflasyon verisi yayımlandı",
            "basin@kurum.example.gov.tr",
            "Bu ayın istatistiklerini bültenimizde bulabilirsiniz.",
        )
    )
    assert result.decision == "SIL"


@pytest.mark.parametrize(
    "subject",
    [
        "Please reset your password",
        "Reset your Acme password",
        "Oyun Sitesi | Yeni Şifre Talebi",
        "Şifreniz",
        "Yeni Konumdan Girişini Doğrula",
        "Just one more step to join Acme",
        "Confirm your email to get started",
        "Activate Your Acme Account!",
        "Acme Üyelik Onaylaması",
        "İade talebi",
        "Depolama alanınız doldu",
        "Depolama alanı sınırınızı aştınız",
        "[Action Required] You've reached your bandwidth limit",
        "example.com was deleted from your account",
        "Acme sunucu silme",
        "\"rapor.zip\" dosyanızın bağlantısının süresi 2 gün içinde doluyor",
        "Transfer bağlantınız başarıyla oluşturuldu",
        "Yeni bir depolama planı etkinleştirdiniz",
        "Tebrikler - artık Premium üyesisiniz",
        "Çocuğun cihazına 1 uygulama yüklendi",
        "Deniz K. bir mesaj gönderdi!",
        "Alex sent you a message",
    ],
)
def test_account_notices_are_kept_despite_promotional_footer(subject):
    footer = "Kampanya: %50 indirim fırsatları. Unsubscribe from this list."
    result = fast_analyze(_meta(subject, body=footer))
    assert result.decision == "TUT", result.reason


@pytest.mark.parametrize(
    "subject",
    [
        "Bu fırsatları beğeneceğini düşünüyoruz, büyük indirim",
        "Ends tomorrow - 50% off your first order",
        "Flash sale: discount on new phone plans",
    ],
)
def test_account_guards_do_not_keep_plain_promotions(subject):
    assert fast_analyze(_meta(subject, sender="news@shop.example.com", body="Unsubscribe from this list.")).decision == "SIL"
