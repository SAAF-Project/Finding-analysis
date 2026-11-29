# Finding-analysis · AuditRepAnalysis

## Overzicht / Overview

Finding-analysis ondersteunt de voorbereiding van een audit. Het leest historische auditdocumenten, geeft Claude de uitgelezen bronnen en auditscope, en maakt een Nederlandstalig concept met eerdere bevindingen, een relevantietoelichting per bevinding, prioriteit en aandachtspunten. Een auditor controleert de bronnen en beslist zelf wat in de audit wordt gebruikt.

## Input en output

- Historische PDF, PPTX, XLSX, DOCX of afbeeldingen (PNG, JPEG, GIF, WebP). De lokale browser accepteert maximaal 200 MB upload per verzoek. Optioneel haalt het prototype ondersteunde bestanden uit een SharePoint-map waarvoor de gebruiker zelf toegang heeft.
- Optioneel een opdrachtbrief met extraheerbare tekst en zoektermen. De kijktermijn van 1 tot 10 jaar is sturing voor het model.
- Het scherm en de HTML-, Word- en PDF-downloads tonen hetzelfde concept met bronnaam, jaar of onbekend jaar, prioriteit (Hoog, Middel, Laag), relevantie, bronstatus en uitvoeringsparameters. Het model adviseert over relevantie. Python controleert de uitvoervorm en bronverwijzingen en stelt de leesstatus, aantallen en parameters vast.
- Aan te sluiten op een bestaande auditplanning door handmatige beoordeling. Een numerieke risicoscore, nieuwe bevindingen en export naar het SAAF-bevindingenschema zijn ontwerpopties buiten deze versie.

## Installatie en lokaal gebruik

Getest met Python 3.12. Installeer in een eigen virtuele omgeving.

~~~bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
~~~

Open http://127.0.0.1:5000. Voor de modelroute gebruik je je eigen Anthropic-sleutel in de browser of stel je lokaal `ANTHROPIC_API_KEY` in. Een serversleutel blijft aan de serverkant. De browser waarschuwt vóór gebruik van de modelroute. Gebruik voor oefening uitsluitend synthetische documenten. De app draait lokaal met de debugger uit. Een gedeelde uitrol vereist toegangscontrole en een afzonderlijk besluit.

## Demo en verificatie zonder provider

~~~bash
python -m pip install -r requirements-dev.txt
python scripts/validate_criteria.py
python evals/trace_case.py --dry-run --case empty
python -m pytest -q tests/test_finding_analysis.py
~~~

De dry-run zet een synthetische fixture om naar DOCX, leest deze en toont de providerinvoer. Kies `normal`, `injection` of `empty`. Zonder modusschakelaar is de runner ook offline. De tests gebruiken Flask TestClient en de geïnstalleerde Anthropic SDK met een mocktransport. Ze controleren de upload, afgewezen en complete providerantwoorden, bronstatus en de echte HTML-, Word- en PDF-uitvoer.

De aparte traceoptie uit de oorspronkelijke bijdrage is bedoeld voor een eventueel afzonderlijk goedgekeurd synthetisch experiment. Die route gebruikt Anthropic en verstuurt tracegegevens naar ORQ en valt buiten deze demo, CI en verificatie.

## Model en dataverwerking

De app stuurt de uitgelezen brontekst, geselecteerde afbeeldingen, opdrachtbrieftekst en zoektermen naar de Anthropic Messages API met `claude-opus-4-6`. De gewone app-route maakt maximaal één providerverzoek per analyse en heeft SDK-telemetrie uitgeschakeld. Verwerkingsregio en bewaartermijn bij de provider zijn nog onbevestigd.

De app verwijdert tijdelijke bronbestanden na het uitlezen en houdt alleen de gegenereerde concepten in `uploads/<id>/`. Verwijder de lokale conceptrapporten wanneer ze niet meer nodig zijn. Die rapporten kunnen passages en bestandsnamen bevatten. De app heeft geen accounts of automatische bewaartermijn voor downloads.

## Beperkingen en menselijke beoordeling / Limitations

Per bestand wordt maximaal 4.000 tekens verwerkt, met maximaal 15 PDF-pagina’s, 60 gevulde rijen per XLSX-blad en vier afbeeldingen per batch. Er is geen OCR. Leesstatus gaat over de ondersteunde extractie, waaronder tekst en tabellen in DOCX. Controleer altijd de bronlijst en de oorspronkelijke stukken. De bronverwijzing noemt een bestandslabel. De inhoudelijke onderbouwing, het jaar, de selectie en de prioriteit blijven modeladvies.

Bij Word volgen de alinea’s en tabellen op hoofdniveau de volgorde in het document. Bij Excel gebruikt de app de opgeslagen formule-uitkomsten. De bronstatus meldt ontbrekende uitkomsten in de bekeken rijen. Een werkmap zonder leesbare waarden levert geen brontekst op.

Iedere uitvoer vermeldt het conceptkarakter en het model. De tool geeft geen oordeel over conformiteit en verleent geen auditgoedkeuring. Voor gebruik in een audit is expliciete menselijke beoordeling nodig. Zie de criteria en de nog open bewijsvereisten in [AUDIT-CRITERIA.md](AUDIT-CRITERIA.md).

## Guardrails

Analyse leest gekozen bronnen en schrijft lokale conceptdownloads. Een facultatieve SharePoint-import leest de aangewezen map. De normale analyse wijzigt geen bronstukken en stuurt geen rapporten door. [agent.yaml](agent.yaml) beschrijft dit mandaat.

## Licentie en contact

De repository bevat nog geen vastgelegde licentie. De oorspronkelijke documentatie noemt Amber van der Weijden bij het ontwikkelwerk. Acceptatie van het onderhouderschap en het voorkeurscontact zijn nog onbevestigd. De oorspronkelijke documentatie- en rubricbijdragen blijven in de Git-geschiedenis.
