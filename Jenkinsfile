pipeline {
  agent any
  stages {
    stage('Test') {
      steps {
        sh '''
		export HTTP_PROXY="http://zathras:password1!@172.16.1.2:3128"
		export HTTPS_PROXY="http://zathras:password1!@172.16.1.2:3128"

		python3 -m venv .venv 
		.venv/bin/python -m pip install -r requirements.txt
		.venv/bin/python -m pytest
		'''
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
