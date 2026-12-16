"""Vergelijk expliciete functiegegevens zonder selectie of externe verwerking."""

from workflow import as_list, words


def compare(job, row, direct):
    target = words(job["functiegebied"])
    signals = []
    if direct:
        labels = as_list(row["functies_json"])
    else:
        labels = as_list(row["tags_json"]) + [row.get("desired_functions")]
    if target and any(target <= words(label) for label in labels):
        signals.append("Functie komt voor in de opgegeven voorkeuren of tags")
    if direct:
        answers = {
            a.get("vraag") for a in as_list(row["eis_antwoorden_json"])
            if isinstance(a, dict) and isinstance(a.get("vraag"), str)
            and str(a.get("antwoord") or "").strip()
        }
        requirements = [s for s in as_list(job["eisen_json"]) if isinstance(s, str)]
        if requirements:
            n = sum(q in answers for q in requirements)
            signals.append(f"{n} van {len(requirements)} eisen beantwoord. Controleer de inhoud")
    else:
        if job.get("sector") and row["vakgebied"] in (job["sector"], "Beide specialisaties"):
            signals.append("Vakgebied sluit aan")
        if row["voorkeur"] in ("zzp", "detachering") and job.get("contractvorm"):
            signals.append("Contractvorm sluit aan" if row["voorkeur"] in words(job["contractvorm"])
                           else "Contractvoorkeur wijkt af")
        if row.get("hours_max") is not None and job.get("uren_min") is not None:
            signals.append("Urenmaximum past bij minimum" if row["hours_max"] >= job["uren_min"]
                           else "Urenmaximum lager dan gevraagd")
    return " · ".join(signals) or "Functie en eisen handmatig controleren"
