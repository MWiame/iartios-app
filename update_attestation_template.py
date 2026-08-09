"""Réinitialise le modèle d'attestation avec ses variables Word."""

from pathlib import Path
import re
import zipfile


TEMPLATE = Path(__file__).with_name("Attestation_stage.docx")
TEMPORARY = TEMPLATE.with_suffix(".docx.tmp")

REPLACEMENTS = {
    "Mlle MANNI WIAME Wiame": "{{civilite}} {{nom_stagiaire}} {{prenom_stagiaire}}",
    (
        " étudiant(e) en Genie informatique et réseaux à EMSI Fes, a effectué un stage "
        "au sein de notre entreprise du 01 juillet 2026 au 01 septembre 2026, "
        "au poste de coputer use dans le service iT."
    ): (
        " étudiant(e) en {{formation}} à {{etablissement}}, a effectué un stage au sein "
        "de notre entreprise du {{date_debut}} au {{date_fin}}, en qualité de {{titre_stage}}."
    ),
    (
        "Durant cette période, Mlle MANNI WIAME a fait preuve de sérieux et d'assiduité "
        "dans les tâches qui lui ont été confiées."
    ): (
        "Les tâches effectuées pendant ce stage sont : {{taches_effectuees}}. Durant cette "
        "période, {{civilite}} {{nom_stagiaire}} a fait preuve de sérieux et d'assiduité "
        "dans les tâches qui lui ont été confiées."
    ),
    "Fait à Fès, le aujourdhui": "Fait à Fès, le {{date}}",
}


with zipfile.ZipFile(TEMPLATE, "r") as source, zipfile.ZipFile(
    TEMPORARY, "w", zipfile.ZIP_DEFLATED
) as destination:
    for item in source.infolist():
        content = source.read(item.filename)
        if item.filename == "word/document.xml":
            text = content.decode("utf-8")
            for old, new in REPLACEMENTS.items():
                text = text.replace(old, new)
            text = text.replace(
                "Les tâches effectuées pendant ce stage sont : {{taches_effectuees}}. ",
                "",
            )
            text = re.sub(
                r"Les tâches effectuées pendant ce stage sont : .*?\. (?=Durant cette période)",
                "",
                text,
            )
            content = text.encode("utf-8")
        destination.writestr(item, content)

TEMPORARY.replace(TEMPLATE)
