// Deploy SQL ViewBuilder to the app server by building on the server itself.
//
// Flow: ssh to the server -> clone or pull the repo -> docker compose build -> docker compose up -d -> verify.
// Compose runs with --env-file backend/.env so ${SVB_PORT} etc. in docker-compose.yml come from that one file.
// Nothing is built or pushed on Jenkins, so no build agent / EC2 start-stop / registry is involved.
//
// Job:   Pipeline script from SCM, this repo, branch */dev-1.0, script path Jenkinsfile.
// Needs: - Jenkins "SSH Username with private key" credential (id below) for webuser@SERVER_HOST.
//        - The server can `git clone` REPO_URL (e.g. a read-only deploy key for webuser on that repo).
//        - backend/.env created by hand on the server. This pipeline never writes it.
//        - webuser can run docker (docker group) and has the compose plugin.

// Runs body with the SSH key in $SSH_KEY (no SSH Agent plugin needed).
def withSsh(Closure body) {
  withCredentials([sshUserPrivateKey(credentialsId: env.SSH_CRED_ID, keyFileVariable: 'SSH_KEY')]) {
    body()
  }
}

pipeline {
  agent any

  parameters {
    string(name: 'BRANCH', defaultValue: 'dev-1.0', description: 'Branch to deploy')
  }

  options {
    disableConcurrentBuilds()
    timeout(time: 30, unit: 'MINUTES')
    timestamps()
    buildDiscarder(logRotator(numToKeepStr: '30'))
  }

  environment {
    SERVER_HOST = '15.206.77.216'
    SERVER_USER = 'webuser'
    SSH_CRED_ID = 'qa-webuser-ssh'
    REPO_URL    = 'git@github.com:muhammedafsalpmngxp/view-builder-well-monitoring.git'
    BASE_DIR    = '/home/webuser/projects'
    APP_DIR     = '/home/webuser/projects/view-builder-well-monitoring'
  }

  stages {
    stage('Preflight') {
      steps {
        withSsh {
          sh '''
            ssh() { command ssh -i "$SSH_KEY" -o IdentitiesOnly=yes "$@"; }
            ssh -o StrictHostKeyChecking=accept-new "$SERVER_USER@$SERVER_HOST" 'bash -s' <<'REMOTE'
set -eu
docker compose version
mkdir -p /home/webuser/projects
if [ -d /home/webuser/projects/view-builder-well-monitoring/.git ] \
   && [ ! -f /home/webuser/projects/view-builder-well-monitoring/backend/.env ]; then
  echo "ERROR: /home/webuser/projects/view-builder-well-monitoring/backend/.env is missing."
  echo "Create it on the server (cp backend/.env.example backend/.env, then fill it in) and re-run."
  exit 1
fi
REMOTE
          '''
        }
      }
    }

    stage('Sync code') {
      steps {
        withSsh {
          sh '''
            ssh() { command ssh -i "$SSH_KEY" -o IdentitiesOnly=yes "$@"; }
            ssh -o StrictHostKeyChecking=accept-new "$SERVER_USER@$SERVER_HOST" \
              "BRANCH='$BRANCH' REPO_URL='$REPO_URL' BASE_DIR='$BASE_DIR' APP_DIR='$APP_DIR' bash -s" <<'REMOTE'
set -eu
export GIT_SSH_COMMAND="ssh -o StrictHostKeyChecking=accept-new"
if [ ! -d "$APP_DIR/.git" ]; then
  git clone "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"
git fetch --prune origin
git checkout -f "$BRANCH"
git reset --hard "origin/$BRANCH"
echo "Deploying $BRANCH @ $(git rev-parse --short=12 HEAD)"
if [ ! -f backend/.env ]; then
  echo "ERROR: $APP_DIR/backend/.env does not exist yet. Repo is now cloned; create the .env (cp backend/.env.example backend/.env) and re-run."
  exit 1
fi
REMOTE
          '''
        }
      }
    }

    stage('Build') {
      steps {
        withSsh {
          sh 'ssh() { command ssh -i "$SSH_KEY" -o IdentitiesOnly=yes "$@"; }; ssh "$SERVER_USER@$SERVER_HOST" "cd \'$APP_DIR\' && docker compose --env-file backend/.env build"'
        }
      }
    }

    stage('Deploy') {
      steps {
        withSsh {
          sh 'ssh() { command ssh -i "$SSH_KEY" -o IdentitiesOnly=yes "$@"; }; ssh "$SERVER_USER@$SERVER_HOST" "cd \'$APP_DIR\' && docker compose --env-file backend/.env up -d && docker image prune -f"'
        }
      }
    }

    stage('Verify') {
      steps {
        withSsh {
          sh '''
            ssh() { command ssh -i "$SSH_KEY" -o IdentitiesOnly=yes "$@"; }
            ssh "$SERVER_USER@$SERVER_HOST" "APP_DIR='$APP_DIR' bash -s" <<'REMOTE'
set -eu
cd "$APP_DIR"
docker compose --env-file backend/.env ps
port=$(grep -E '^SVB_PORT=' backend/.env 2>/dev/null | tail -1 | cut -d= -f2 | tr -d '"' || true)
port=${port:-8090}
for i in $(seq 1 20); do
  if curl -fsS "http://127.0.0.1:${port}/api/health" >/dev/null; then
    echo "OK: /api/health responded on port ${port}"
    exit 0
  fi
  sleep 3
done
echo "ERROR: /api/health did not respond on port ${port}"
exit 1
REMOTE
          '''
        }
      }
    }
  }

  post {
    failure {
      withSsh {
        sh 'ssh() { command ssh -i "$SSH_KEY" -o IdentitiesOnly=yes "$@"; }; ssh "$SERVER_USER@$SERVER_HOST" "cd \'$APP_DIR\' 2>/dev/null && docker compose --env-file backend/.env logs --tail 50" || true'
      }
    }
  }
}
