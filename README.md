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

## Déploiement sur Ubuntu Server

Pour collecter en continu de **04h30 à 01h00** avec redémarrage automatique
au boot et en cas de crash, utilisez le script d’installation :

```bash
sudo bash deployment/install.sh
```

Le script installe quatre unités systemd :

- `tcl-collect.service` — lance le script Python et le redémarre en cas de
  crash (après 10 s).
- `tcl-collect-start.timer` — démarre le service chaque jour à 04h30.
- `tcl-collect-stop.service` + `tcl-collect-stop.timer` — arrête le service
  chaque jour à 01h00.

Les identifiants API sont stockés dans `/etc/tcl-collect/credentials`
(permissions `600`, lisible uniquement par root). Après l’installation,
remplissez ce fichier :

```bash
sudo nano /etc/tcl-collect/credentials
```

```ini
GRANDLYON_API_USERNAME=votre_identifiant
GRANDLYON_API_PASSWORD=votre_mot_de_passe
```

Puis redémarrez le service :

```bash
sudo systemctl restart tcl-collect.service
```

### Commandes utiles

```bash
sudo systemctl status tcl-collect.service    # État du service
journalctl -u tcl-collect.service -f         # Logs en temps réel
systemctl list-timers                        # Prochains déclenchements
sudo systemctl start tcl-collect.service     # Démarrer manuellement
sudo systemctl stop tcl-collect.service      # Arrêter manuellement
```

### Désinstallation

```bash
sudo bash deployment/uninstall.sh
```

Les données collectées dans `data/tcl-passages/` sont conservées.
