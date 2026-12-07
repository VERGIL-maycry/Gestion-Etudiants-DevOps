const csvFile = document.getElementById("csv-file");
if (csvFile) {
  csvFile.addEventListener("change", async () => {
    const file = csvFile.files[0];
    const status = document.getElementById("csv-status");
    const textarea = document.getElementById("csv");
    if (!file) return;
    if (file.size > 65536) {
      status.textContent = "Ce fichier dépasse la limite de 64 Ko.";
      csvFile.value = "";
      return;
    }
    try {
      textarea.value = await file.text();
      status.textContent = file.name + " est prêt pour la prévisualisation.";
    } catch {
      status.textContent = "Le fichier n’a pas pu être lu. Vous pouvez coller le CSV dans le champ.";
    }
  });
}
