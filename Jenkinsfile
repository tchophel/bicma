// BICMA: one pipeline for the backend (Django) and the frontend (React/nginx).
// Same credentials and tools as the existing backend job:
//   sonar-scanner tool, sonarqube-server, sonarqube-creds, harbor-creds, SAFETY_API_KEY_ID, Sonam-C-gitlab-creds
pipeline {
    agent any

    parameters {
        string(name: 'BRANCH', defaultValue: 'main', description: 'Branch to build')
        choice(name: 'ZAP_MODE', choices: ['baseline', 'full'], description: 'baseline = passive, safe on the live site. full = ACTIVE attack scan: use it only on staging.')
        string(name: 'TARGET_URL', defaultValue: 'https://bicma-cms.systems.gov.bt', description: 'Site that ZAP scans')
        booleanParam(name: 'RUN_K6', defaultValue: true, description: 'Run the k6 load test (read-only: public pages and GET endpoints only)')
        string(name: 'K6_VUS', defaultValue: '5', description: 'k6 virtual users (keep small on the live site)')
        booleanParam(name: 'PUSH_IMAGES', defaultValue: true, description: 'Push the images to Harbor')
    }

    environment {
        PROJECT_NAME    = 'bicma'
        GIT_REPO        = 'https://code.neyduetewa.gov.bt/govtech/fy-26-27/bicma-complaint-system/bicma.git'

        HARBOR_REGISTRY = 'hub.neyduetewa.gov.bt'
        BACKEND_IMAGE   = "${HARBOR_REGISTRY}/bicma-backend/bicma"
        FRONTEND_IMAGE  = "${HARBOR_REGISTRY}/bicma-complaint-system/bicma-complaint-system"
        IMAGE_TAG       = "${env.BUILD_NUMBER}"

        ZAP_IMAGE       = 'ghcr.io/zaproxy/zaproxy:stable'
        SCA_IMAGE       = 'ghcr.io/google/osv-scanner'
        SCANNER_HOME    = tool 'sonar-scanner'
        REPORT_DIR      = 'reports'
    }

    stages {

        stage('Clone Repository') {
            steps {
                checkout([$class: 'GitSCM',
                    branches: [[name: "*/${params.BRANCH}"]],
                    userRemoteConfigs: [[
                        url: "${GIT_REPO}",
                        credentialsId: 'Sonam-C-gitlab-creds'
                    ]]
                ])
                sh "mkdir -p ${REPORT_DIR} && chmod 777 ${REPORT_DIR}"
            }
        }

        // One SonarQube project per module: bicma-backend and bicma-frontend.
        stage('Static Code Analysis') {
            steps {
                script {
                    def modules = [
                        [dir: 'backend',  key: "${PROJECT_NAME}-backend",
                         args: "-Dsonar.sources=. -Dsonar.language=py -Dsonar.python.version=3.12 " +
                               "-Dsonar.exclusions=**/migrations/**,**/__pycache__/**,**/seed/**,**/tests/**,**/venv/**,**/media/**,**/Dockerfile*,**/requirements*.txt"],
                        [dir: 'frontend', key: "${PROJECT_NAME}-frontend",
                         args: "-Dsonar.sources=src -Dsonar.exclusions=**/node_modules/**,**/dist/**"]
                    ]
                    modules.each { m ->
                        dir(m.dir) {
                            withSonarQubeEnv('sonarqube-server') {
                                sh """
                                    ${SCANNER_HOME}/bin/sonar-scanner \
                                        -Dsonar.projectKey=${m.key} \
                                        -Dsonar.projectName=${m.key} \
                                        -Dsonar.projectVersion=${BUILD_NUMBER} \
                                        ${m.args}
                                """
                            }
                            // Must wait right after each analysis, before the next one starts.
                            timeout(time: 10, unit: 'MINUTES') {
                                waitForQualityGate abortPipeline: false, credentialsId: 'sonarqube-creds'
                            }
                        }
                    }
                }
            }
        }

        stage('OSV-Scanner SCA (Docker)') {
            steps {
                script {
                    [[dir: 'backend',  file: 'requirements.txt'],
                     [dir: 'frontend', file: 'package-lock.json']].each { m ->
                        dir(m.dir) {
                            sh """
                                docker run --rm \
                                    -v \$(pwd):/app \
                                    ${SCA_IMAGE} \
                                        --lockfile=/app/${m.file} \
                                        --format html \
                                    > ../${REPORT_DIR}/${PROJECT_NAME}-${m.dir}-OSV-Report-${BUILD_NUMBER}.html || true
                            """
                        }
                    }
                }
            }
        }

        stage('Python Dependency Scan with Safety') {
            steps {
                withCredentials([string(credentialsId: 'SAFETY_API_KEY_ID', variable: 'SAFETY_API_KEY')]) {
                    dir('backend') {
                        sh """
                            docker run --rm \
                                -v \$(pwd):/target \
                                ghcr.io/pyupio/safety \
                                    --key ${SAFETY_API_KEY} \
                                    --stage cicd scan \
                                    --target /target \
                                    --output json \
                                > ../${REPORT_DIR}/${PROJECT_NAME}-safety-report.json || true
                        """
                    }
                }
            }
        }

        stage('NPM Dependency Audit') {
            steps {
                dir('frontend') {
                    sh """
                        docker run --rm -v \$(pwd):/app -w /app node:22-alpine \
                            npm audit --omit=dev --json \
                            > ../${REPORT_DIR}/${PROJECT_NAME}-npm-audit.json || true
                    """
                }
            }
        }

        stage('Build and Push Docker Images') {
            steps {
                withCredentials([usernamePassword(
                    credentialsId: 'harbor-creds',
                    passwordVariable: 'HARBOR_PASSWORD',
                    usernameVariable: 'HARBOR_USERNAME'
                )]) {
                    sh 'echo "$HARBOR_PASSWORD" | docker login $HARBOR_REGISTRY -u "$HARBOR_USERNAME" --password-stdin'
                    // The production Dockerfiles pin linux/amd64 themselves.
                    dir('backend')  { sh "docker build -f Dockerfile.prod -t ${BACKEND_IMAGE}:${IMAGE_TAG}  -t ${BACKEND_IMAGE}:latest  --no-cache ." }
                    dir('frontend') { sh "docker build -f Dockerfile.prod -t ${FRONTEND_IMAGE}:${IMAGE_TAG} -t ${FRONTEND_IMAGE}:latest --no-cache ." }
                    script {
                        if (params.PUSH_IMAGES) {
                            sh """
                                docker push ${BACKEND_IMAGE}:${IMAGE_TAG}
                                docker push ${BACKEND_IMAGE}:latest
                                docker push ${FRONTEND_IMAGE}:${IMAGE_TAG}
                                docker push ${FRONTEND_IMAGE}:latest
                            """
                        }
                    }
                    sh 'docker logout $HARBOR_REGISTRY || true'
                }
            }
        }

        stage('Trivy Image Scan') {
            steps {
                script {
                    [[name: 'backend',  image: "${BACKEND_IMAGE}:${IMAGE_TAG}"],
                     [name: 'frontend', image: "${FRONTEND_IMAGE}:${IMAGE_TAG}"]].each { m ->
                        sh """
                            trivy image \
                                --format template \
                                --template @/usr/local/share/trivy/templates/html.tpl \
                                --output ${REPORT_DIR}/${PROJECT_NAME}-${m.name}-Trivy-Report-${BUILD_NUMBER}.html \
                                --severity HIGH,CRITICAL \
                                ${m.image}
                        """
                    }
                }
            }
        }

        // Read-only load test (backend/k6/load.js). Fails the build if more than 2% of requests fail or p95 is over 1.5 s.
        stage('k6 Load Test') {
            when { expression { params.RUN_K6 } }
            steps {
                sh """
                    docker run --rm --user 0:0 \
                        -v \$(pwd)/backend/k6:/k6:ro \
                        -v \$(pwd)/${REPORT_DIR}:/out:rw \
                        grafana/k6 run \
                        -e BASE_URL=${params.TARGET_URL} -e VUS=${params.K6_VUS} \
                        --summary-export=/out/${PROJECT_NAME}-k6-summary.json \
                        /k6/load.js
                """
            }
        }

        // The site is one address (the frontend proxies /api to the backend), so one ZAP scan covers both.
        stage('DAST Scan') {
            steps {
                script {
                    def zapScript = (params.ZAP_MODE == 'full') ? 'zap-full-scan.py' : 'zap-baseline.py'
                    if (params.ZAP_MODE == 'full' && params.TARGET_URL.contains('bicma-cms.systems.gov.bt')) {
                        echo 'WARNING: a full (active) scan is running against the live site. Use a staging address for this.'
                    }
                    def scanOutput = sh(script: """
                        docker run --rm \
                            --user 0:0 \
                            --memory 2g \
                            -v \$(pwd)/${REPORT_DIR}:/zap/wrk/:rw \
                            ${ZAP_IMAGE} \
                            ${zapScript} \
                            -t ${params.TARGET_URL} \
                            -r ${PROJECT_NAME}-zap.html \
                            -x ${PROJECT_NAME}-zap.xml \
                            -J ${PROJECT_NAME}-zap.json \
                            -m 5 \
                            -z "-config connection.timeoutInSecs=30 -config api.disablekey=true" || true
                    """, returnStdout: true)
                    writeFile file: "${REPORT_DIR}/zap-scan-output.txt", text: scanOutput
                }
            }
        }
    }

    post {
        always {
            archiveArtifacts artifacts: 'reports/*', fingerprint: true, allowEmptyArchive: true
            echo 'Sonar, OSV, Safety, npm audit, Trivy and ZAP reports archived.'

            sh 'docker rmi -f ${BACKEND_IMAGE}:${IMAGE_TAG} ${BACKEND_IMAGE}:latest || true'
            sh 'docker rmi -f ${FRONTEND_IMAGE}:${IMAGE_TAG} ${FRONTEND_IMAGE}:latest || true'

            cleanWs()
        }
    }
}
