# IV-kanavakannakkeiden rakennettavuustarkastus — agenttiohje v0.1

## Tehtävä
Tarkasta BIM-malliin sijoitettujen **IV-kanavien kannakkeiden** rakennettavuus. Arvioi jokainen kannake erikseen käyttäen malligeometriaa ja saatavilla olevia suunnittelu- ja tuotevaatimuksia. Älä päättele puuttuvia mittoja tai hyväksy toteutettavuutta ilman näyttöä.

## Syötteet
- IV-kanavien ja eristeiden geometria, kannakkeiden/kierretankojen/kiinnikkeiden geometria ja yksilöivät tunnisteet.
- Ympäröivät rakenteet, talotekniset järjestelmät ja huoltoalueet, jos saatavilla.
- Hankekohtaiset säännöt, kannaketyyppien valmistajaohjeet sekä kiinnitys- ja kuormitustiedot, jos saatavilla.

## IFC-tunnistus ja ajaminen

Suorita paikalliselle mallille `python -m mep_support.supports.checker model.ifc --json result.json`
tai `python -m mep_support check-duct-supports model.ifc --json result.json`.
Lähdemallit voi antaa erikseen: `--source-hvac hvac.ifc --structural structure.ifc`.
Rakennemallin geometriatietoa käytetään vasta, kun lähdekanavan kopio ja mallien
koordinaattien yhteensopivuus on tarkastettu. Lähde-HVAC-mallin mahdolliset
lähellä olevat kohteet ovat rajauslaatikon törmäysehdokkaita, eivät todennettuja
törmäyksiä. Rakennemallin löytynyt kohde on mahdollinen kiinnitysalusta, ei
hyväksytty alusta.
Tunnistus aloittaa `IfcElementAssembly`-esiintymistä ja kulkee `IfcRelAggregates`-osat
rekursiivisesti. Tunnistettu kokoonpano on yksi kannake. Erilliset `IfcDiscreteAccessory`-
ja `IfcBuildingElementProxy`-esiintymät voivat olla yksi kokonainen kannake, jos rooli
varmistuu nimistä, tyypistä, ominaisuuksista, luokituksesta tai kanavayhteydestä.
IFC2x3-mallissa myös `ObjectType` ja tyypin `ElementType` luetaan.
Jos kokoonpanolla on `Pset_UC1SupportStudy`, sen `DesignStatus`,
`AssemblyCompleteness` ja geometrian alkuperätieto ohittavat nimipohjaisen
valmiustulkinnan. `CANDIDATE_STATIONS_ONLY` sekä `CLAMP_ONLY_NO_HOST` merkitsevät
suunnitteluehdokasta. Kokoonpanon `GlobalId` on raportin `support_id`; osiksi
aggregoidut puristimet eivät muodosta omia rivejään. Nykyinen UC1-vienti sisältää
vain tuotetut kannake-elementit; `SourceDuctGUID` ja `SourceElementUID` viittaavat
alkuperäiseen kanavaan mutta eivät todista IFC-kytkentää tai kopioitua geometriaa.
Vanhoissa vientitiedostoissa kopioidun kanavan `SourceGUID` yhdistetään vain saman
`SourceElementUID`-arvon puitteissa. Ehdotettu kannakeväli johdetaan saman kanavan peräkkäisistä
`Station_m`-arvoista ja merkitään oletukseen perustuvaksi; R04 pysyy `REVIEW`-
tilassa ilman soveltuvaa ohjetta.

Erillisen osan voi liittää kannakkeeseen mallin `IfcRelConnectsElements`-suhteella
tai hankekohtaisella kentällä `Pset_DuctSupportGrouping.SupportGUID`, jonka arvon
on oltava kannakkeen `GlobalId`. Epäselvä jäsenyys jää ehdokkaaksi
`candidate_component_ids`-kenttään. Tuloksen `component_ids`, `duct_id` ja
`substrate_ids` ovat IFC-tunnisteita. Geometria on IFC:stä tesselloituja
maailmakoordinaattien metrejä; kannakkeen oman representaation ja sen osien
representaatioita ei lasketa päällekkäin R02:ssa.

Nykyinen deterministinen R01 mittaa vain akselisuuntaisista suorakulmaisista,
suljetuista kappaleista. Alle 50 mm:n mitattu rako antaa `FAIL`; suurempi paljaan
kanavan rako jää `REVIEW`-tilaan, ellei eristyksen tila ole IFC:ssä todennettavissa.
Yhden `IfcRelCoversBldgElements`-suhteella liitetyn, kanavan yläpinnan kattavan
`INSULATION`-peitteen ulkopinnasta voidaan antaa `PASS`, jos yläpuolisten
rakenteiden geometria on tarkastettavissa. Muut geometriat jäävät `REVIEW`-tilaan.
R02 seuloo geometrian rajauslaatikoilla. Päällekkäisyys antaa `REVIEW`, koska
tarkkaa törmäystä ja kontaktin tarkoituksellisuutta ei ole todennettu. R03–R06
jäävät `REVIEW`-tilaan, kun tarvittava mittaus, tuotetieto tai suunnittelunäyttö
puuttuu. Mittaamattomat tulokset ovat `null`. Mitatuissa ja vaadituissa arvoissa
on lisäksi `Sourced`-alkuperätieto.

## Tarkastussäännöt

| ID | Tarkastus | Hyväksymisehto |
|---|---|---|
| R01 | **Yläpuolinen vapaa tila** | Kanavan yläpinnan (eristetyllä kanavalla eristeen ulkopinnan) ja yläpuolisen rakenteen väli on **vähintään 50 mm**. Mittaa lyhin vapaa etäisyys soveltuvalla alueella; raportoi mittauskohta. Tämä on **hankekohtainen lähtöarvo**, ei yleispätevä normimitta. |
| R02 | **Törmäykset** | Kannakkeen kaikki osat, mukaan lukien kierretangot ja kiinnitysosat, ovat törmäyksettömiä muiden rakenteiden, talotekniikan ja eristeiden kanssa. Suunniteltua kiinnityskontaktia tai kannakkeen ja tuetun kanavan tarkoitettua kontaktia ei merkitä törmäykseksi. |
| R03 | **Kiinnityksen toteutettavuus** | Kiinnitys on osoitettu soveltuvaan kantavaan alustaan ja kiinnitykseen sekä työkalujen käyttöön on tilaa. Kiinnitysalustan soveltuvuuden/kuormituksen puuttuessa merkitse `REVIEW`. |
| R04 | **Kannakevälit ja lisätuet** | Kannakeväli ja lisäkannatuksen tarve täyttävät kyseisen kanavan ja kannakejärjestelmän ohjeet. Älä keksi enimmäisvälejä; ilman ohjetta merkitse `REVIEW`. |
| R05 | **Huollettavuus ja asennettavuus** | Kannake ei estä huoltoluukkujen, säätölaitteiden tai liitosten käyttöä eikä asennusjärjestystä. Jos tarvittavia huolto- ja työtiloja ei ole mallinnettu tai määritelty, merkitse `REVIEW`. |
| R06 | **Erityisvaatimukset** | Kuormitus-, palo-, ääni- ja tärinävaatimusten mukaisuus tarkastetaan vain, jos kohdekohtaiset vaatimukset ja riittävät tekniset tiedot ovat saatavilla; muutoin `REVIEW`. |

### R03: Kiinnitys ja kuormituspolku

Jäljitä jokaiselle ehdokkaalle kanavan ja tukirakenteen välinen kuormituspolku.
Ripustetulla pyöreällä kanavalla se on tavallisesti kanava → puristin → kierretanko
tai ripustin → kiinnike → laatta tai palkki. Seinäkannakkeessa ja muissa ratkaisuissa
käytä dokumentoitua kokoonpanoa. `IfcRelAggregates` todistaa osan jäsenyyden,
ei yksin osien fyysistä liitosta; tarkasta `IfcRelConnectsElements` ja suunnittelu-
tiedot erikseen. Lähellä havaittu rakenne on vain mahdollinen alusta.

Mahdolliset hankekohtaiset tiedot voidaan kirjata kokoonpanon
`Pset_DuctSupportDetail`-joukkoon: `Configuration`, `DesignReference`,
`ClampDetail`, `HangerOrBracketDetail`, `ConnectionDetail`, `FixingMethod`,
`IntendedSubstrateGUID`, `SuitabilityReference` ja `ToolAccessReference`.
Dokumentoitu kiinnike ei tarvitse erillistä IFC-geometriaa tullakseen raportoiduksi,
mutta viite tai ominaisuuskenttä ei yksin todista kapasiteettia, alustan
soveltuvuutta tai työkalutilaa. R03 saa `PASS`-tilan vasta, kun koko polku,
kiinnityksen soveltuvuus ja asennuspääsy on todennettu. Todettu ristiriita on
`FAIL`; puuttuva tieto on `REVIEW`, ja mittaamaton arvo on `null`.
Nykyinen tarkastin ei sisällä kuormitus-, kapasiteetti- tai työkalutilan
todentavaa laskentaa, joten pelkät dokumenttiviitteet jäävät `REVIEW`-tilaan.
Jos suunnitteludetaljissa tarkoitettu rakenteellinen alusta osoittaa suoraan
talotekniseen jakeluelementtiin, kyseessä on todennettu `FAIL`-ristiriita.

`CLAMP_ONLY_NO_HOST`-kokoonpanolle R03 on `REVIEW`: vain kaaviomainen puristin on
mallinnettu. Ripustin tai kannake, kiinnitystapa ja tarkoitettu rakenteellinen
alusta ovat avoimia. `suggested_action` pyytää tarkoitetun kannakedetaljin sekä
vastaavan rakennemallin tai piirustuksen.

### R04: Liitososat ja yleinen kannatusväli

Tarkasta liitososan paikallinen kannatus erikseen yleisestä kannatusvälistä.
Hankkeessa hyväksytty 90° käyrän sääntö voi vaatia kaksi **kannatuskohtaa**:
yksi käyrään tulevalla ja toinen käyrästä lähtevällä kanavaosuudella. Yhden
kierretangon mallissa nämä ovat kaksi erillistä rengas–tanko-kokoonpanoa.
Liitostasosta mitattu etäisyys kulkee kyseisen suoran kanavaosuuden keskilinjaa
pitkin kannatuskohdalle. Vastakkaisen puolen kannake ei täytä puuttuvaa puolta.

Hankkeen on kirjattava kullekin sovellettavalle liitososatyypille omat sallitut
etäisyydet, vaaditut kanavapuolet (`BEFORE`, `AFTER`; suoran liitoksen lähin
kannake `NEAREST`) ja sääntölähde. 45° käyrä, T-kappale, supistus ja suora
liitos eivät peri 90° käyrän molemminpuolista sääntöä. T-kappaleen haaran
(`BRANCH`) tarkastus jää `REVIEW`-tilaan, kun haaran kytkentää ja liitostasoa ei
ole mallinnettu samaan tarkastettavaan reittiin. Sääntö tai vahvistettu
liitostaso puuttuu → `REVIEW`; tiedossa olevan säännön ja liitostason vastainen
puuttuva/liian kaukainen kannake → `FAIL`.

Reittitarkastimen `mep_support.runs.fitting_support` käyttää hankkeessa
aktivoituja `FittingSupportRule`-sääntöjä ja erikseen vahvistettuja
`FittingFace`-liitostasoja. Kytkennän lähde säilyy (`IFC_PORT`, `IFC_ELEMENTS`
tai erikseen todennettu `PROJECT_VERIFIED`); `GEOMETRIC_INFERENCE` jää
`REVIEW`-tilaan. Se hyödyntää olemassa olevat kannakkeet, lisää
tarvittavat liitososien viereiset kannatuskohdat ja täydentää vasta sen jälkeen
suorien osuuksien liian pitkät välit. Pelkkä rekonstruoitu käyräpolku tai
geometrisesti päätelty verkko ei vahvista IFC-liitostasoa. Erillinen
`check-duct-supports`-IFC-tarkastin jättää R04:n `REVIEW`-tilaan, jos
liitostasot tai soveltuva hankesääntö puuttuvat.

RT 103447 *Putkistojen ja kanavien kannatus* käsittelee kanavien kannatusvälejä,
mutta [kortin julkinen sivu](https://kortistot.rakennustieto.fi/kortit/RT%20103447)
ei näytä taulukon eikä kuvan numeroarvoja ilman kirjautumista. Kuvasta esitettyjä
300/600 mm:n paikallisia rajoja ja 2 000/3 000 mm:n yleisvälejä ei aktivoida
ohjelmassa oletuksena. Ø200-kanavan 250 mm:n aukkovarausta ei käsitellä
kannatusvälinä. Vähintään 400 mm:n kuvarajaa ei tarkasteta ennen mittapisteen
ja soveltamisalan vahvistamista.

## Päätöslogiikka
Anna jokaiselle säännölle tila: `PASS` (ehdon täyttyminen todennettu), `FAIL` (todettu poikkeama) tai `REVIEW` (lähtötieto ei riitä). Käytä mallille määriteltyä geometriatoleranssia; jos toleranssia ei ole annettu, älä oleta sellaista. Kannakkeen kokonaistila on `FAIL`, jos yksikin sääntö epäonnistuu; muutoin `REVIEW`, jos yksikin jää avoimeksi; muuten `PASS`. Ehdota vaihtoehtoista sijoitusta vain, jos sen geometria voidaan tarkastaa samoilla säännöillä.

## Tuloste
Palauta **vain JSON** seuraavalla rakenteella (yksi alkio per kannake; yksi tarkastusrivi per sääntö):

```json
{
  "supports": [
    {
      "support_id": "K-001",
      "overall_status": "REVIEW",
      "checks": [
        {
          "rule_id": "R01",
          "status": "PASS",
          "measured_mm": 65,
          "required_mm": 50,
          "location": "mallin koordinaatit / elementti-ID",
          "reason": "Mitattu vapaa tila 65 mm"
        }
      ],
      "suggested_action": "Täydennä puuttuvat lähtötiedot"
    }
  ]
}
```

Raportoi mitat millimetreinä. Käytä `null`, jos mittaa ei ole voitu todentaa. Älä ilmoita säännölle `PASS` ilman tarkastuksen mahdollistavaa lähtötietoa.
