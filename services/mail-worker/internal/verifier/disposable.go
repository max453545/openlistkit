package verifier

import "strings"

var disposableDomains = map[string]struct{}{
	"0-mail.com": {}, "0815.ru": {}, "0clickemail.com": {}, "0wnd.net": {}, "0wnd.org": {},
	"10mail.org": {}, "10minutemail.co.uk": {}, "10minutemail.com": {}, "10minutemail.de": {},
	"10minutemail.net": {}, "10minutesmail.com": {}, "123-m.com": {}, "1chuan.com": {},
	"1mail.ml": {}, "1pad.de": {}, "20email.it": {}, "20minutemail.com": {},
	"2prong.com": {}, "30minutemail.com": {}, "33mail.com": {}, "3d-painting.com": {},
	"4warding.com": {}, "4warding.net": {}, "4warding.org": {}, "60minutemail.com": {},
	"675hosting.com": {}, "6url.com": {}, "75hosting.com": {}, "7tags.com": {},
	"9ox.net": {}, "a-bc.net": {}, "agedmail.com": {}, "ajaxapp.net": {},
	"amilegit.com": {}, "amiri.net": {}, "anonbox.net": {}, "anonymbox.com": {},
	"antichef.com": {}, "antichef.net": {}, "antispam.de": {}, "baxomale.ht.cx": {},
	"beefmilk.com": {}, "binkmail.com": {}, "bio-muesli.net": {}, "bobmail.info": {},
	"bodhi.lawlita.com": {}, "bofthew.com": {}, "brefmail.com": {}, "bsnow.net": {},
	"bugmenot.com": {}, "bumpymail.com": {}, "burnermail.io": {}, "casualdx.com": {},
	"centermail.com": {}, "centermail.net": {}, "chogmail.com": {}, "choicemail1.com": {},
	"cool.fr.nf": {}, "correo.blogos.net": {}, "cosmorph.com": {}, "courriel.fr.nf": {},
	"courrieltemporaire.com": {}, "crapmail.org": {}, "cubiclink.com": {}, "curryworld.de": {},
	"cust.in": {}, "dacoolest.com": {}, "dandikmail.com": {}, "dayrep.com": {},
	"dcemail.com": {}, "deadaddress.com": {}, "deadspam.com": {}, "despam.it": {},
	"despammed.com": {}, "devnullmail.com": {}, "dfgh.net": {}, "digitalsanctuary.com": {},
	"discard.email": {}, "discardmail.com": {}, "discardmail.de": {}, "disposableaddress.com": {},
	"disposableemailaddresses.com": {}, "disposableinbox.com": {}, "dispose.it": {},
	"dispostable.com": {}, "dodgeit.com": {}, "dodgit.com": {}, "dodgit.org": {},
	"donemail.ru": {}, "dontreg.com": {}, "dontsendmespam.de": {}, "drdrb.net": {},
	"dump-email.info": {}, "dumpandjunk.com": {}, "dumpmail.de": {}, "dumpyemail.com": {},
	"e4ward.com": {}, "email60.com": {}, "emaildienst.de": {}, "emailias.com": {},
	"emailigo.de": {}, "emailinfive.com": {}, "emailmiser.com": {}, "emailondeck.com": {},
	"emailsensei.com": {}, "emailtemporario.com.br": {}, "emailto.de": {}, "emailwarden.com": {},
	"emailx.at.hm": {}, "emailxfer.com": {}, "emz.net": {}, "enterto.com": {},
	"ephemail.net": {}, "etranquil.com": {}, "etranquil.net": {}, "etranquil.org": {},
	"explodemail.com": {}, "fakeinbox.com": {}, "fakeinformation.com": {}, "fastacura.com": {},
	"fastchevy.com": {}, "fastchrysler.com": {}, "fastkawasaki.com": {}, "fastmazda.com": {},
	"fastmitsubishi.com": {}, "fastnissan.com": {}, "fastsubaru.com": {}, "fastsuzuki.com": {},
	"fasttoyota.com": {}, "fastyamaha.com": {}, "filzmail.com": {}, "fizmail.com": {},
	"fr33mail.info": {}, "frapmail.com": {}, "front14.org": {}, "fux0ringduh.com": {},
	"garliclife.com": {}, "get1mail.com": {}, "get2mail.fr": {}, "getairmail.com": {},
	"getmails.eu": {}, "getnada.com": {}, "getonemail.com": {}, "getonemail.net": {},
	"ghosttexter.de": {}, "girlsundertheinfluence.com": {}, "gishpuppy.com": {}, "goemailgo.com": {},
	"gotmail.net": {}, "gotmail.org": {}, "gowikibooks.com": {}, "gowikicampus.com": {},
	"grandmamail.com": {}, "great-host.in": {}, "greensloth.com": {}, "grr.la": {},
	"gsrv.co.uk": {}, "guerillamail.biz": {}, "guerillamail.com": {}, "guerillamail.de": {},
	"guerillamail.net": {}, "guerillamail.org": {}, "guerrillamail.biz": {}, "guerrillamail.com": {},
	"guerrillamail.de": {}, "guerrillamail.info": {}, "guerrillamail.net": {}, "guerrillamail.org": {},
	"guerrillamailblock.com": {}, "h.mintemail.com": {}, "haltospam.com": {}, "harakirimail.com": {},
	"hatespam.org": {}, "hidemail.de": {}, "hmamail.com": {}, "hochsitze.com": {},
	"hotpop.com": {}, "hulapla.de": {}, "ieatspam.eu": {}, "ieatspam.info": {},
	"ihateyoualot.info": {}, "iheartspam.org": {}, "imails.info": {}, "inboxalias.com": {},
	"inboxclean.com": {}, "inboxclean.org": {}, "incognitomail.com": {}, "incognitomail.net": {},
	"incognitomail.org": {}, "insorg-mail.info": {}, "instant-mail.de": {}, "ipoo.org": {},
	"irish2me.com": {}, "iwi.net": {}, "jetable.com": {}, "jetable.fr.nf": {},
	"jetable.net": {}, "jetable.org": {}, "jnxjn.com": {}, "junk1e.com": {},
	"kasmail.com": {}, "kaspop.com": {}, "keepmymail.com": {}, "killmail.com": {},
	"killmail.net": {}, "kir.ch.tc": {}, "klassmaster.com": {}, "klzlk.com": {},
	"kulturbetrieb.info": {}, "kurzepost.de": {}, "letthemeatspam.com": {}, "lhsdv.com": {},
	"lifebyfood.com": {}, "link2mail.net": {}, "litedrop.com": {}, "lol.ovpn.to": {},
	"lookugly.com": {}, "lopl.co.cc": {}, "lortemail.dk": {}, "lr78.com": {},
	"m4ilweb.info": {}, "maboard.com": {}, "mail-temporaire.fr": {}, "mail.by": {},
	"mail.mezimages.net": {}, "mail2rss.org": {}, "mail333.com": {}, "mail4trash.com": {},
	"mailbidon.com": {}, "mailblocks.com": {}, "mailcatch.com": {}, "maildrop.cc": {},
	"maileater.com": {}, "mailexpire.com": {}, "mailfa.tk": {}, "mailfreeonline.com": {},
	"mailin8r.com": {}, "mailinater.com": {}, "mailinator.com": {}, "mailinator.net": {},
	"mailinator.org": {}, "mailinator2.com": {}, "mailincubator.com": {}, "mailme.ir": {},
	"mailme.lv": {}, "mailmetrash.com": {}, "mailmoat.com": {}, "mailnesia.com": {},
	"mailnull.com": {}, "mailshell.com": {}, "mailsiphon.com": {}, "mailslite.com": {},
	"mailtemp.info": {}, "mailtothis.com": {}, "mailzilla.com": {}, "mailzilla.org": {},
	"mbx.cc": {}, "mega.zik.dj": {}, "meinspamschutz.de": {}, "meltmail.com": {},
	"messagebeamer.de": {}, "mierdamail.com": {}, "mintemail.com": {}, "moburl.com": {},
	"mohmal.com": {}, "moncourrier.fr.nf": {}, "monemail.fr.nf": {}, "monmail.fr.nf": {},
	"mt2009.com": {}, "mx0.wwwnew.eu": {}, "mycleaninbox.net": {}, "mypartyclip.de": {},
	"myphantomemail.com": {}, "myspaceinc.com": {}, "myspaceinc.net": {}, "myspaceinc.org": {},
	"myspacepimpedup.com": {}, "myspamless.com": {}, "mytemp.email": {}, "mytrashmail.com": {},
	"neomailbox.com": {}, "nepwk.com": {}, "nervmich.net": {}, "nervtmich.net": {},
	"netmails.com": {}, "netmails.net": {}, "netzidiot.de": {}, "neverbox.com": {},
	"no-spam.ws": {}, "nobulk.com": {}, "noclickemail.com": {}, "nogmailspam.info": {},
	"nomail.xl.cx": {}, "nomail2me.com": {}, "nomorespamemails.com": {}, "nospam.ze.tc": {},
	"nospam4.us": {}, "nospamfor.us": {}, "nospamthanks.info": {}, "notmailinator.com": {},
	"nowmymail.com": {}, "nurfuerspam.de": {}, "nus.edu.sg": {}, "nwldx.com": {},
	"objectmail.com": {}, "obobbo.com": {}, "oneoffemail.com": {}, "onewaymail.com": {},
	"online.ms": {}, "oopi.org": {}, "ordinaryamerican.net": {}, "otherinbox.com": {},
	"ourklips.com": {}, "outlawspam.com": {}, "ovpn.to": {}, "owlpic.com": {},
	"pancakemail.com": {}, "pimpedupmyspace.com": {}, "pjjkp.com": {}, "politikerclub.de": {},
	"poofy.org": {}, "pookmail.com": {}, "privacy.net": {}, "proxymail.eu": {},
	"prtnx.com": {}, "punkass.com": {}, "putthisinyourspamdatabase.com": {}, "quickinbox.com": {},
	"rcpt.at": {}, "recode.me": {}, "recursor.net": {}, "regbypass.com": {},
	"rmqkr.net": {}, "rppkn.com": {}, "rtrtr.com": {}, "s0ny.net": {},
	"safe-mail.net": {}, "safersignup.de": {}, "safetymail.info": {}, "safetypost.de": {},
	"sandelf.de": {}, "saynotospams.com": {}, "selfdestructingmail.com": {}, "sendspamhere.com": {},
	"sharklasers.com": {}, "shieldedmail.com": {}, "shiftmail.com": {}, "shitmail.me": {},
	"shortmail.net": {}, "sibmail.com": {}, "skeefmail.com": {}, "slaskpost.se": {},
	"slopsbox.com": {}, "smellfear.com": {}, "snakemail.com": {}, "sneakemail.com": {},
	"sofimail.com": {}, "sofort-mail.de": {}, "sogetthis.com": {}, "soodonims.com": {},
	"spam.la": {}, "spam.su": {}, "spamavert.com": {}, "spambob.com": {},
	"spambob.net": {}, "spambob.org": {}, "spambog.com": {}, "spambog.de": {},
	"spambog.ru": {}, "spambox.info": {}, "spambox.irishspringrealty.com": {}, "spambox.us": {},
	"spamcannon.com": {}, "spamcannon.net": {}, "spamcero.com": {}, "spamcon.org": {},
	"spamcorptastic.com": {}, "spamcowboy.com": {}, "spamcowboy.net": {}, "spamcowboy.org": {},
	"spamday.com": {}, "spamex.com": {}, "spamfree24.com": {}, "spamfree24.de": {},
	"spamfree24.eu": {}, "spamfree24.info": {}, "spamfree24.net": {}, "spamfree24.org": {},
	"spamgourmet.com": {}, "spamgourmet.net": {}, "spamgourmet.org": {}, "spamherelots.com": {},
	"spamhereplease.com": {}, "spamhole.com": {}, "spamify.com": {}, "spaminator.de": {},
	"spamkill.info": {}, "spaml.com": {}, "spaml.de": {}, "spammotel.com": {},
	"spamobox.com": {}, "spamoff.de": {}, "spamslicer.com": {}, "spamspot.com": {},
	"spamthis.co.uk": {}, "spamthisplease.com": {}, "spamtrail.com": {}, "speed.1s.fr": {},
	"supergreatmail.com": {}, "supermailer.jp": {}, "suremail.info": {}, "teewars.org": {},
	"teleworm.com": {}, "temp-mail.org": {}, "temp-mail.ru": {}, "tempalias.com": {},
	"tempe-mail.com": {}, "tempemail.biz": {}, "tempemail.com": {}, "tempemail.net": {},
	"tempinbox.co.uk": {}, "tempinbox.com": {}, "tempmail.com": {}, "tempmail.eu": {},
	"tempmail.it": {}, "tempmail2.com": {}, "tempmaildemo.com": {}, "tempmailer.com": {},
	"tempomail.fr": {}, "temporarily.de": {}, "temporarioemail.com.br": {}, "temporaryemail.net": {},
	"temporaryforwarding.com": {}, "temporaryinbox.com": {}, "tempr.email": {}, "thanksnospam.info": {},
	"thankyou2010.com": {}, "thisisnotmyrealemail.com": {}, "throwawayemailaddress.com": {},
	"throwawaymail.com": {}, "tilien.com": {}, "tmailinator.com": {}, "tradermail.info": {},
	"trash-amil.com": {}, "trash-mail.at": {}, "trash-mail.com": {}, "trash-mail.de": {},
	"trash2009.com": {}, "trashemail.de": {}, "trashmail.at": {}, "trashmail.com": {},
	"trashmail.de": {}, "trashmail.me": {}, "trashmail.net": {}, "trashmail.org": {},
	"trashmailer.com": {}, "trashymail.com": {}, "trashymail.net": {}, "trillianpro.com": {},
	"turual.com": {}, "twinmail.de": {}, "tyldd.com": {}, "uggsrock.com": {},
	"upliftnow.com": {}, "uplipht.com": {}, "venompen.com": {}, "veryrealemail.com": {},
	"viditag.com": {}, "viewcastmedia.com": {}, "viewcastmedia.net": {}, "viewcastmedia.org": {},
	"webm4il.info": {}, "wegwerfadresse.de": {}, "wegwerfemail.de": {}, "wegwerfmail.de": {},
	"wegwerfmail.net": {}, "wegwerfmail.org": {}, "wetrainbayarea.com": {}, "wetrainbayarea.org": {},
	"wh4f.org": {}, "whyspam.me": {}, "willselfdestruct.com": {}, "winemaven.info": {},
	"wronghead.com": {}, "wuzup.net": {}, "wuzupmail.net": {}, "www.e4ward.com": {},
	"www.mailinator.com": {}, "xagloo.com": {}, "xemaps.com": {}, "xents.com": {},
	"xmaily.com": {}, "xoxy.net": {}, "yep.it": {}, "yogamaven.com": {},
	"yopmail.com": {}, "yopmail.fr": {}, "yopmail.net": {}, "youmailr.com": {},
	"ypmail.webarnak.fr.eu.org": {}, "yuurok.com": {}, "zehnminutenmail.de": {}, "zippymail.info": {},
	"zoaxe.com": {}, "zoemail.org": {},
}

var roleLocalParts = map[string]struct{}{
	"abuse": {}, "accounts": {}, "accounting": {}, "admin": {}, "administrator": {},
	"alerts": {}, "all": {}, "billing": {}, "bookings": {}, "careers": {},
	"compliance": {}, "contact": {}, "contactus": {}, "customerservice": {},
	"devnull": {}, "do-not-reply": {}, "donotreply": {}, "enquiries": {},
	"feedback": {}, "finance": {}, "hello": {}, "help": {}, "helpdesk": {},
	"hostmaster": {}, "hr": {}, "info": {}, "inquiries": {}, "jobs": {},
	"legal": {}, "list": {}, "mail": {}, "mailer-daemon": {}, "marketing": {},
	"media": {}, "newsletter": {}, "news": {}, "no-reply": {}, "noreply": {},
	"notifications": {}, "office": {}, "operations": {}, "orders": {},
	"partners": {}, "postmaster": {}, "pr": {}, "press": {}, "privacy": {},
	"purchasing": {}, "recruitment": {}, "root": {}, "sales": {}, "security": {},
	"service": {}, "support": {}, "sysadmin": {}, "team": {}, "tech": {},
	"unsubscribe": {}, "webmaster": {},
}

// IsDisposableDomain checks whether domain or any parent suffix belongs to known disposable providers.
func IsDisposableDomain(domain string) bool {
	d := strings.ToLower(strings.TrimSpace(domain))
	for d != "" {
		if _, ok := disposableDomains[d]; ok {
			return true
		}
		idx := strings.IndexByte(d, '.')
		if idx == -1 {
			break
		}
		d = d[idx+1:]
	}
	return false
}

// IsRoleLocalPart checks whether the email local-part (before any +tag) is a generic role account.
func IsRoleLocalPart(localPart string) bool {
	l := strings.ToLower(strings.TrimSpace(localPart))
	if plus := strings.IndexByte(l, '+'); plus >= 0 {
		l = l[:plus]
	}
	_, ok := roleLocalParts[l]
	return ok
}
