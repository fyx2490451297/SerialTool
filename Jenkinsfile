pipeline {
  agent any
  options {
    disableConcurrentBuilds()
    skipDefaultCheckout(true)
    buildDiscarder(logRotator(numToKeepStr: '30'))
    timeout(time: 30, unit: 'MINUTES')
  }
  triggers {
    cron('TZ=Asia/Shanghai\n15 2 * * *')
  }
  environment {
    QT_QPA_PLATFORM = 'offscreen'
    PYTHONUTF8 = '1'
    PIP_DISABLE_PIP_VERSION_CHECK = '1'
  }
  stages {
    stage('Checkout') {
      steps {
        deleteDir()
        script {
          def revision = checkout scm
          currentBuild.description = "${env.BRANCH_NAME} ${revision.GIT_COMMIT.take(12)}"
        }
      }
    }
    stage('Python environment') {
      steps {
        sh '''python3 -m venv .venv
wheels=$HOME/.cache/serialtool-wheels
.venv/bin/python -m pip install --no-index --find-links="$wheels" -r requirements-dev.txt 'setuptools>=77' wheel || .venv/bin/python -m pip install --only-binary=:all: --find-links="$wheels" -r requirements-dev.txt 'setuptools>=77' wheel
.venv/bin/python -m pip check'''
      }
    }
    stage('Ruff, pytest and Qt smoke') {
      steps {
        sh '''export HOME="$WORKSPACE/.test-home"
mkdir -p "$HOME" reports
export FONTCONFIG_FILE="$HOME/fonts.conf"
cat > "$FONTCONFIG_FILE" <<'EOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <include>/etc/fonts/fonts.conf</include>
  <match target="pattern"><test name="family"><string>Segoe UI</string></test><edit name="family" mode="prepend" binding="strong"><string>Liberation Sans</string></edit></match>
  <match target="pattern"><test name="family"><string>Microsoft YaHei</string></test><edit name="family" mode="prepend" binding="strong"><string>Liberation Sans</string></edit></match>
  <match target="pattern"><test name="family"><string>sans-serif</string></test><edit name="family" mode="prepend" binding="strong"><string>Liberation Sans</string></edit></match>
</fontconfig>
EOF
fc-match 'Segoe UI'

.venv/bin/python test.py -- --junitxml=reports/pytest.xml'''
      }
    }
    stage('Build Python wheel') {
      steps {
        sh '''.venv/bin/python -m pip wheel . --no-deps --no-build-isolation -w dist
.venv/bin/python -m pip install --no-deps dist/*.whl
.venv/bin/python -I -c "import serialtool.app; from importlib.metadata import version; print(version('serialtool'))"'''
        archiveArtifacts artifacts: 'dist/*.whl', fingerprint: true
      }
    }
  }
  post {
    always {
      script {
        if (fileExists('reports/pytest.xml')) {
          junit testResults: 'reports/pytest.xml', skipPublishingChecks: true
        }
      }
    }
    cleanup { deleteDir() }
  }
}
