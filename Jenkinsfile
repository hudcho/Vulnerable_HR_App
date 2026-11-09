pipeline {
  agent any
  stages {
    stage('Test') {
      steps {
        sh 'python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt && python -m pytest'
      }
    }
    stage('Deploy') {
      steps {
        sh 'sudo rsync -a --delete --exclude .git --exclude .venv ./ /opt/hrportal/'
        sh 'sudo chown -R hrapp:hrapp /opt/hrportal'
        sh 'sudo systemctl restart hrportal'
      }
    }
  }
}
