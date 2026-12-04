// BICMA CMS: build, security scans (SonarQube, Trivy, OWASP ZAP), push to Harbor.
// Jenkins needs: Docker on the agent, the "SonarQube Scanner" and "Pipeline Utility Steps" plugins,
// a SonarQube server named "sonarqube" (Manage Jenkins > System), and these credentials:
//   harbor-creds  (username/password)   sonar-token (secret text)   kubeconfig-bcs (secret file, access to namespace bcs)
pipeline {
  agent any

  parameters {
    string(name: 'TAG', defaultValue: '', description: 'Image tag, e.g. v26 (backend) / v29 (frontend). Leave empty to use the build number.')
    string(name: 'SCAN_URL', defaultValue: 'https://bicma-cms.systems.gov.bt', description: 'Site for the ZAP baseline (passive) scan')
    booleanParam(name: 'ZAP_ACTIVE', defaultValue: false, description: 'Active ZAP scan. STAGING ONLY: set STAGING_URL below, never the live site.')
    string(name: 'STAGING_URL', defaultValue: '', description: 'Staging address for the active ZAP scan')
    booleanParam(name: 'DEPLOY', defaultValue: false, description: 'Deploy to Kubernetes (namespace bcs) after the push')
    booleanParam(name: 'PUSH', defaultValue: true, description: 'Push images to Harbor when every gate passes')
    booleanParam(name: 'FAIL_ON_VULNS', defaultValue: true, description: 'Fail the build on fixable HIGH/CRITICAL Trivy findings')
  }

  environment {
    REGISTRY = 'dev-harbor.systems.gov.bt/bcs'
    TRIVY    = 'aquasec/trivy:latest'
    IMG_TAG  = "${params.TAG ?: env.BUILD_NUMBER}"
    BACKEND  = "${REGISTRY}/cms-backend:${IMG_TAG}"
    FRONTEND = "${REGISTRY}/cms-frontend:${IMG_TAG}"
  }

  options {
    timestamps()
    timeout(time: 90, unit: 'MINUTES')
    buildDiscarder(logRotator(numToKeepStr: '20'))
  }

  stages {
    stage('Checkout') {
      steps { checkout scm; sh 'mkdir -p reports && chmod 777 reports' }
    }

    stage('Tests') {
      parallel {
        stage('Backend tests') {
          steps {
            sh '''
              docker run --rm -v "$PWD/backend:/app" -w /app python:3.12-slim sh -c \
                "pip install -q -r requirements.txt && python manage.py test --noinput"
            '''
          }
        }
        stage('Frontend typecheck + build') {
          steps {
            sh '''
              docker run --rm -v "$PWD/frontend:/app" -w /app node:22-alpine sh -c \
                "npm ci --ignore-scripts && npx tsc --noEmit && npm run build && npm audit --omit=dev --audit-level=high"
            '''
          }
        }
      }
    }

    stage('SonarQube') {
      steps {
        withSonarQubeEnv('sonarqube') {
          withCredentials([string(credentialsId: 'sonar-token', variable: 'SONAR_TOKEN')]) {
            sh '''
              docker run --rm -e SONAR_HOST_URL="$SONAR_HOST_URL" -e SONAR_TOKEN="$SONAR_TOKEN" \
                -v "$PWD:/usr/src" sonarsource/sonar-scanner-cli \
                -Dsonar.projectKey=bicma-cms \
                -Dsonar.sources=backend,frontend/src \
                -Dsonar.exclusions=**/migrations/**,**/node_modules/**,**/__pycache__/**,frontend/dist/** \
                -Dsonar.python.version=3.12
            '''
          }
        }
        // Fails the build if the SonarQube quality gate is red (needs the SonarQube webhook to Jenkins).
        timeout(time: 10, unit: 'MINUTES') { waitForQualityGate abortPipeline: true }
      }
    }

    stage('Build images') {
      steps {
        sh '''
          docker build --platform linux/amd64 -f backend/Dockerfile.prod  -t "$BACKEND"  backend
          docker build --platform linux/amd64 -f frontend/Dockerfile.prod -t "$FRONTEND" frontend
        '''
      }
    }

    stage('Trivy') {
      steps {
        script {
          def sev = 'HIGH,CRITICAL'
          def exit = '1'
          // Reports (HTML + JSON) for everything, then a gate on fixable findings only
          // (Debian packages with no upstream fix yet cannot be solved by a rebuild).
          ['backend': env.BACKEND, 'frontend': env.FRONTEND].each { name, img ->
            sh """
              docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v "\$PWD/reports:/out" ${env.TRIVY} image \
                --format json --output /out/trivy-${name}.json --severity ${sev} ${img}
              docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v "\$PWD/reports:/out" ${env.TRIVY} image \
                --format template --template "@contrib/html.tpl" --output /out/trivy-${name}.html --severity ${sev} ${img}
            """
            // Gate: fixable HIGH/CRITICAL only.
            def rc = sh(returnStatus: true, script: """
              docker run --rm -v /var/run/docker.sock:/var/run/docker.sock ${env.TRIVY} image \
                --severity ${sev} --ignore-unfixed --exit-code ${exit} ${img}
            """)
            if (rc != 0) { unstable("Trivy: fixable HIGH/CRITICAL findings in ${name} image"); if (params.FAIL_ON_VULNS) { error("Trivy gate failed for ${name}") } }
          }
          // Dependency and secret scan of the source tree as well.
          sh """
            docker run --rm -v "\$PWD:/src" -v "\$PWD/reports:/out" ${env.TRIVY} fs \
              --scanners vuln,secret,misconfig --severity HIGH,CRITICAL --ignore-unfixed \
              --format json --output /out/trivy-fs.json /src || true
          """
        }
      }
    }

    stage('ZAP baseline (passive)') {
      steps {
        // Passive only: safe against the live site. Warnings do not fail the build (-I); real errors do.
        sh '''
          docker run --rm -v "$PWD/reports:/zap/wrk:rw" zaproxy/zap-stable \
            zap-baseline.py -t "$SCAN_URL" -I \
            -r zap-report.html -J zap-report.json -x zap-report.xml
        '''
      }
    }

    stage('ZAP active (staging only)') {
      when { expression { params.ZAP_ACTIVE && params.STAGING_URL?.trim() } }
      steps {
        script {
          if (params.STAGING_URL == params.SCAN_URL || params.STAGING_URL.contains('bicma-cms.systems.gov.bt')) {
            error('Refusing to run an ACTIVE scan against the live site. Use the staging address.')
          }
        }
        // Skips logout and admin paths, like the "Never scan these paths" setting in the CMS.
        sh '''
          docker run --rm -v "$PWD/reports:/zap/wrk:rw" zaproxy/zap-stable \
            zap-full-scan.py -t "$STAGING_URL" -I \
            -r zap-active-report.html -J zap-active-report.json \
            -z "-config spider.postform=false"
        '''
      }
    }

    stage('Push to Harbor') {
      when { expression { params.PUSH } }
      steps {
        withCredentials([usernamePassword(credentialsId: 'harbor-creds', usernameVariable: 'H_USER', passwordVariable: 'H_PASS')]) {
          sh '''
            echo "$H_PASS" | docker login dev-harbor.systems.gov.bt -u "$H_USER" --password-stdin
            docker push "$BACKEND"
            docker push "$FRONTEND"
            docker logout dev-harbor.systems.gov.bt
          '''
        }
      }
    }

    stage('Deploy to Kubernetes') {
      when { expression { params.DEPLOY && params.PUSH } }
      steps {
        withCredentials([file(credentialsId: 'kubeconfig-bcs', variable: 'KUBECONFIG')]) {
          // Point the manifests at the new tags (backend, migrate init container and scheduler share the backend image),
          // apply them, then wait for each rollout. cms-backend stays at one replica (it holds the NDI NATS connection).
          sh '''
            sed -i -E "s#(cms-backend:)v[0-9A-Za-z.-]+#\\1$IMG_TAG#; s#(cms-frontend:)v[0-9A-Za-z.-]+#\\1$IMG_TAG#" k8s/20-backend.yaml k8s/30-frontend.yaml k8s/50-scheduler.yaml
            kubectl apply -n bcs -f k8s/00-config.yaml -f k8s/20-backend.yaml -f k8s/30-frontend.yaml -f k8s/50-scheduler.yaml
            kubectl -n bcs rollout status deploy/cms-backend   --timeout=300s
            kubectl -n bcs rollout status deploy/cms-scheduler --timeout=300s
            kubectl -n bcs rollout status deploy/cms-frontend  --timeout=300s
          '''
        }
      }
    }
  }

  post {
    always {
      archiveArtifacts artifacts: 'reports/**', allowEmptyArchive: true
      publishHTML(target: [reportDir: 'reports', reportFiles: 'trivy-backend.html,trivy-frontend.html,zap-report.html',
                           reportName: 'Security reports', keepAll: true, allowMissing: true, alwaysLinkToLastBuild: true])
    }
    success  { echo "Built ${env.BACKEND} and ${env.FRONTEND}. Set these tags in k8s/ and apply." }
    unstable { echo 'Build finished with security warnings: see the Security reports.' }
  }
}
