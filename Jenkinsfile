// Pipeline Jenkins de restaurant-api : la « fiche recette » que le chef suit à chaque commande.
// Même logique que la CI GitHub Actions, plus un scan de sécurité de l'image (Trivy).
//
// Jenkins tourne lui-même dans un conteneur et pilote le Docker de la machine (socket monté).
// Pour que les conteneurs lancés voient le code, on partage le volume de Jenkins : --volumes-from jenkins.

pipeline {
    agent any

    options {
        timestamps()                       // l'heure devant chaque ligne de log
        timeout(time: 20, unit: 'MINUTES') // un build bloqué est arrêté
        disableConcurrentBuilds()          // un seul build à la fois
    }

    environment {
        IMAGE     = 'restaurant-api'
        TAG       = "build-${env.BUILD_NUMBER}"   // version traçable : n° de build (le commit est mis en étiquette de l'image)
        CONTENEUR = "api-test-${env.BUILD_NUMBER}"
    }

    stages {
        // 1. Le code est-il propre et correct ?
        stage('Qualité : lint et tests') {
            steps {
                sh '''
                    docker run --rm --volumes-from jenkins -w "$WORKSPACE" python:3.14-slim sh -c "
                        pip install --quiet --no-cache-dir -r requirements-dev.txt &&
                        ruff check . &&
                        python -m pytest -v
                    "
                '''
            }
        }

        // 2. Construire l'image, étiquetée par le build et le commit
        stage('Build de l\'image') {
            steps {
                sh 'docker build --label "git-commit=$GIT_COMMIT" -t "$IMAGE:$TAG" .'
            }
        }

        // 3. L'image démarre-t-elle et répond-elle comme un vrai service ? (tests de non-régression)
        stage('Test du conteneur') {
            steps {
                sh '''
                    docker run -d --name "$CONTENEUR" "$IMAGE:$TAG"

                    # Attendre l'état healthy (HEALTHCHECK du Dockerfile)
                    for i in $(seq 1 20); do
                        etat=$(docker inspect --format '{{.State.Health.Status}}' "$CONTENEUR")
                        echo "essai $i : $etat"
                        [ "$etat" = "healthy" ] && break
                        sleep 3
                    done
                    [ "$etat" = "healthy" ] || { docker logs "$CONTENEUR"; exit 1; }

                    # Un client curl qui partage le réseau du conteneur : localhost:8000 = l'API
                    client="docker run --rm --network container:$CONTENEUR curlimages/curl"
                    $client -fsS localhost:8000/health
                    $client -fsS localhost:8000/plats | grep -q Couscous
                    test "$($client -s -o /dev/null -w '%{http_code}' localhost:8000/plats/99)" = "404"
                    $client -fsS localhost:8000/metrics | grep -q http_requests_total

                    # Sécurité : l'appli ne doit pas tourner en root
                    test "$(docker exec "$CONTENEUR" id -u)" != "0"
                '''
            }
        }

        // 4. Scan de sécurité : l'image contient-elle des failles connues (CVE) ?
        stage('Scan de sécurité (Trivy)') {
            steps {
                sh '''
                    # Rapport complet (HIGH et CRITICAL), gardé comme artefact du build
                    docker run --rm -v /var/run/docker.sock:/var/run/docker.sock --volumes-from jenkins \
                        aquasec/trivy image --severity HIGH,CRITICAL --output "$WORKSPACE/rapport-trivy.txt" "$IMAGE:$TAG"
                    cat rapport-trivy.txt

                    # Porte de sécurité : le build échoue s'il reste une faille CRITICAL qui a déjà un correctif
                    docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
                        aquasec/trivy image --severity CRITICAL --ignore-unfixed --exit-code 1 --quiet "$IMAGE:$TAG"
                '''
            }
        }
    }

    post {
        always {
            sh 'docker rm -f "$CONTENEUR" || true'                       // ranger la cuisine, même en cas d'échec
            archiveArtifacts artifacts: 'rapport-trivy.txt', allowEmptyArchive: true
        }
        success { echo "Image $IMAGE:$TAG testée et scannée : prête à être livrée." }
        failure { echo "Échec : voir l'étape en rouge et ses logs." }
    }
}
