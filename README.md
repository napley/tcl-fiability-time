# tcl-fiability-time

## Collecte des prochains passages

Le script `scripts/collect_tcl_passages.py` télécharge les données temps réel
TCL et Rhônexpress toutes les 30 secondes et enregistre chaque réponse JSON
horodatée en UTC dans `data/tcl-passages/`. Les instantanés sont ignorés par
Git. L’API exige une authentification HTTP Basic : configurez les variables
d’environnement `GRANDLYON_API_USERNAME` et `GRANDLYON_API_PASSWORD` avec les
identifiants fournis par data.grandlyon.com avant de lancer le script. Ne
stockez pas ces identifiants dans le dépôt.

Au premier cycle après le changement de jour UTC, le script regroupe les
instantanés JSON des journées terminées dans une archive `YYYY-MM-DD.tar.gz`.
Il vérifie l’archive avant de supprimer les fichiers JSON correspondants.
L’archivage se fait en arrière-plan pour ne pas retarder la collecte. En cas
d’échec, les fichiers source sont conservés et l’erreur est affichée.

```bash
python3 scripts/collect_tcl_passages.py
```

Arrêtez la collecte avec `Ctrl+C`. Le répertoire de sortie et l’intervalle
peuvent être personnalisés :

```bash
python3 scripts/collect_tcl_passages.py --output-dir ./archives --interval 30
```
